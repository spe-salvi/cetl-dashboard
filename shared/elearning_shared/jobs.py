"""
In-memory job registry with SSE-friendly event streaming.

A ``Job`` wraps a long-running async function so a FastAPI endpoint can
kick it off, return an ID immediately, and let the client either stream
events over Server-Sent Events or poll a snapshot.

Model
-----
- ``JobRegistry`` — process-wide dict of jobs, no persistence.
- ``Job``          — id, tool name, who started it, ``JobStatus``, timestamps,
  result / error, event stream.
- ``Event``        — one entry on the stream: ``type``, ``data``, ``timestamp``.
- ``JobStatus``    — pending → running → succeeded | failed | cancelled.

Single-subscriber
-----------------
Each job's stream has one asyncio.Queue and one intended consumer. If the
subscriber goes away mid-run — browser refresh, connection drop — they
lose the tail and must fall back to ``Job.snapshot()`` for the final
state. This is intentional for now; the ``emit()`` and ``stream()`` API
is designed so a future upgrade to multi-subscriber (with event replay
for late joiners) can be a drop-in change.

Terminal events
---------------
On completion the runner emits one of ``result``, ``error``, or
``cancelled`` before closing the stream. Consumers can therefore learn
the outcome from the stream itself rather than polling ``snapshot()``
after ``stream()`` returns.

Who started it
--------------
``submit`` reads ``elearning_shared.request_context.current_request`` (set
by the API's activity middleware) to record the signed-in user on the job,
and adds the job's id to that request's info so the request's activity
entry can name the job. Outside a request ``Job.user`` is None.

When a job ends, the registry awaits its ``on_finish`` callback, if given
(the API uses it to write the job's outcome to the activity log). A failing
callback is logged and never affects the job.

Usage
-----
::

    from elearning_shared.jobs import JobRegistry

    registry = JobRegistry()  # in the FastAPI lifespan

    async def audit_work(job):
        for i, course_id in enumerate(course_ids):
            job.emit("progress", index=i, course_id=course_id)
            await do_one(course_id)
        return {"total": len(course_ids)}

    job = registry.submit(tool="accommodations_audit", work=audit_work)
    # POST returns job.id immediately.

    # Later, in the SSE endpoint:
    async for event in job.stream():
        yield sse_encode(event)
"""

from __future__ import annotations

import asyncio
import enum
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from elearning_shared.request_context import current_request

logger = logging.getLogger(__name__)


class JobStatus(str, enum.Enum):
    """Terminal states are SUCCEEDED, FAILED, and CANCELLED."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Event:
    """One entry on a job's event stream."""

    type: str
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable dict for SSE payloads or logs."""
        return {
            "type": self.type,
            "data": self.data,
            "timestamp": self.timestamp.isoformat(),
        }


class Job:
    """
    A single unit of work with an event stream.

    Created by ``JobRegistry.submit``. The registered ``work`` callable
    receives this Job and can call ``emit()`` to push progress events
    onto the stream. On completion the registry sets terminal state and
    emits one of ``result``, ``error``, or ``cancelled`` before closing.
    """

    def __init__(self, *, id: str, tool: str, user: str | None = None) -> None:
        """Create a PENDING job with an empty event queue; ``JobRegistry.submit`` starts it."""
        self.id = id
        self.tool = tool
        self.user = user
        self.status = JobStatus.PENDING
        self.created_at = datetime.now(timezone.utc)
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None
        self.result: Any = None
        self.error: str | None = None

        # None is the end-of-stream sentinel — placed on the queue after
        # the terminal event so ``stream()`` returns cleanly.
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Producer side — called from work()
    # ------------------------------------------------------------------

    def emit(self, event_type: str, **data: Any) -> None:
        """Push an event to the stream. Non-blocking."""
        self._queue.put_nowait(Event(type=event_type, data=dict(data)))

    # ------------------------------------------------------------------
    # Consumer side — called from the SSE endpoint or a test
    # ------------------------------------------------------------------

    async def stream(self) -> AsyncIterator[Event]:
        """
        Yield events until the job terminates.

        Single-subscriber: only the first caller sees a live stream. On
        terminal status the runner emits ``result`` / ``error`` /
        ``cancelled`` and then closes; this iterator returns.
        """
        while True:
            event = await self._queue.get()
            if event is None:
                return
            yield event

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------

    def cancel(self) -> bool:
        """
        Request cancellation of the running task.

        Returns True if a cancel was actually sent to a live task, False
        if the task was never started or has already finished.
        """
        if self._task is None or self._task.done():
            return False
        return self._task.cancel()

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """JSON-serializable state dict for polling clients."""
        return {
            "id": self.id,
            "tool": self.tool,
            "user": self.user,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "started_at": (
                self.started_at.isoformat() if self.started_at else None
            ),
            "finished_at": (
                self.finished_at.isoformat() if self.finished_at else None
            ),
            "result": self.result,
            "error": self.error,
        }


class JobRegistry:
    """
    Process-wide, in-memory registry of jobs.

    Jobs accumulate for the process lifetime — no automatic garbage
    collection, no persistence across restarts. Both are Phase 4 problems.
    """

    def __init__(
        self,
        *,
        on_finish: Callable[[Job], Awaitable[None]] | None = None,
    ) -> None:
        """Start with no jobs; ``on_finish`` is awaited each time a job ends."""
        self._jobs: dict[str, Job] = {}
        self._on_finish = on_finish

    def submit(
        self,
        *,
        tool: str,
        work: Callable[[Job], Awaitable[Any]],
    ) -> Job:
        """
        Register a job and start it as a background task.

        Returns immediately with the job in ``PENDING`` state; status
        moves to ``RUNNING`` once the task begins executing. Inside an API
        request, the job records the request's user.
        """
        job_id = str(uuid.uuid4())
        info = current_request.get()
        job = Job(id=job_id, tool=tool, user=info.user if info else None)
        if info is not None:
            info.job_ids.append(job_id)
        self._jobs[job_id] = job
        job._task = asyncio.create_task(self._run(job, work))
        return job

    def get(self, job_id: str) -> Job | None:
        """Return a registered job by ID, or None if not found."""
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        """Return all jobs registered in this process, newest last."""
        return list(self._jobs.values())

    # ------------------------------------------------------------------
    # Internal — the task body
    # ------------------------------------------------------------------

    async def _run(
        self,
        job: Job,
        work: Callable[[Job], Awaitable[Any]],
    ) -> None:
        """
        Run ``work(job)``, tracking status and emitting terminal events.

        Terminal event order (per outcome):
            success   → emit "result", status = SUCCEEDED
            failure   → emit "error",  status = FAILED, error captured
            cancelled → emit "cancelled", status = CANCELLED, re-raise

        Followed by the end-of-stream sentinel (None) in ``finally``, then
        the ``on_finish`` callback.
        """
        job.status = JobStatus.RUNNING
        job.started_at = datetime.now(timezone.utc)

        try:
            result = await work(job)
            job.result = result
            job.status = JobStatus.SUCCEEDED
            job.emit("result", result=result)
        except asyncio.CancelledError:
            job.status = JobStatus.CANCELLED
            job.emit("cancelled")
            raise  # propagate so the Task reports cancellation
        except Exception as exc:
            job.error = str(exc) or exc.__class__.__name__
            job.status = JobStatus.FAILED
            job.emit(
                "error",
                error=job.error,
                error_type=exc.__class__.__name__,
            )
            logger.exception("Job %s (%s) failed", job.id, job.tool)
        finally:
            job.finished_at = datetime.now(timezone.utc)
            # Signal end-of-stream to any active subscriber.
            job._queue.put_nowait(None)
            if self._on_finish is not None:
                try:
                    await self._on_finish(job)
                except Exception:
                    logger.exception("on_finish failed for job %s (%s)", job.id, job.tool)
