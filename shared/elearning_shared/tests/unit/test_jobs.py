"""Unit tests for the Job registry and event streaming."""

from __future__ import annotations

import asyncio
import json

import pytest

from elearning_shared.jobs import Event, JobRegistry, JobStatus


async def _wait_for(job, timeout: float = 2.0) -> None:
    """Await the job's underlying task to any terminal state."""
    assert job._task is not None
    await asyncio.wait([job._task], timeout=timeout)


# ---------------------------------------------------------------------------
# Basic run lifecycle
# ---------------------------------------------------------------------------

class TestRunLifecycle:
    async def test_submit_returns_job_with_id_and_tool(self):
        """submit() returns a job with an id and the tool name."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="my_tool", work=work)
        assert job.id
        assert job.tool == "my_tool"

    async def test_success_sets_status_and_result(self):
        """A job whose work returns ends SUCCEEDED with that result."""
        registry = JobRegistry()

        async def work(job):
            return {"count": 5}

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)

        assert job.status == JobStatus.SUCCEEDED
        assert job.result == {"count": 5}
        assert job.error is None

    async def test_failure_sets_status_and_error(self):
        """A job whose work raises ends FAILED with the error message."""
        registry = JobRegistry()

        async def work(job):
            raise ValueError("something broke")

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)

        assert job.status == JobStatus.FAILED
        assert job.error == "something broke"
        assert job.result is None

    async def test_bare_exception_captures_class_name(self):
        """An exception with no message should still yield a non-empty error."""
        registry = JobRegistry()

        class Boom(Exception):
            pass

        async def work(job):
            raise Boom()

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)

        assert job.status == JobStatus.FAILED
        assert job.error == "Boom"

    async def test_timestamps_ordered(self):
        """created_at <= started_at <= finished_at."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)

        assert job.created_at is not None
        assert job.started_at is not None
        assert job.finished_at is not None
        assert job.created_at <= job.started_at <= job.finished_at


# ---------------------------------------------------------------------------
# Event stream
# ---------------------------------------------------------------------------

class TestEventStream:
    async def test_emit_events_reach_stream_in_order(self):
        """Events emitted by the work arrive on the stream in order."""
        registry = JobRegistry()

        async def work(job):
            job.emit("progress", step="one")
            job.emit("progress", step="two")
            return "ok"

        job = registry.submit(tool="test", work=work)
        events = [e async for e in job.stream()]

        types = [e.type for e in events]
        assert types == ["progress", "progress", "result"]
        assert events[0].data == {"step": "one"}
        assert events[1].data == {"step": "two"}

    async def test_terminal_result_event(self):
        """A successful job ends its stream with a result event carrying the return value."""
        registry = JobRegistry()

        async def work(job):
            return 42

        job = registry.submit(tool="test", work=work)
        events = [e async for e in job.stream()]

        assert events[-1].type == "result"
        assert events[-1].data == {"result": 42}

    async def test_terminal_error_event(self):
        """A failed job ends its stream with an error event."""
        registry = JobRegistry()

        async def work(job):
            raise RuntimeError("nope")

        job = registry.submit(tool="test", work=work)
        events = [e async for e in job.stream()]

        assert events[-1].type == "error"
        assert events[-1].data["error"] == "nope"
        assert events[-1].data["error_type"] == "RuntimeError"

    async def test_stream_closes_after_terminal(self):
        """Stream must not hang after the terminal event."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="test", work=work)

        async def collect():
            return [e async for e in job.stream()]

        events = await asyncio.wait_for(collect(), timeout=1.0)
        assert len(events) >= 1

    async def test_late_subscriber_gets_all_events(self):
        """A subscriber that arrives after completion still drains the queue."""
        registry = JobRegistry()

        async def work(job):
            job.emit("progress", i=1)
            job.emit("progress", i=2)
            return "done"

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)

        events = [e async for e in job.stream()]
        types = [e.type for e in events]
        assert types == ["progress", "progress", "result"]


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------

class TestCancellation:
    async def test_cancel_running_job(self):
        """cancel() on a running job ends it CANCELLED."""
        registry = JobRegistry()
        started = asyncio.Event()

        async def work(job):
            started.set()
            await asyncio.sleep(10)

        job = registry.submit(tool="test", work=work)
        await started.wait()

        assert job.cancel() is True
        await _wait_for(job)
        assert job.status == JobStatus.CANCELLED

    async def test_cancel_emits_cancelled_event(self):
        """A cancelled job ends its stream with a cancelled event."""
        registry = JobRegistry()
        started = asyncio.Event()

        async def work(job):
            started.set()
            await asyncio.sleep(10)

        job = registry.submit(tool="test", work=work)
        await started.wait()
        job.cancel()

        events = [e async for e in job.stream()]
        assert events[-1].type == "cancelled"

    async def test_cancel_completed_job_returns_false(self):
        """cancel() on a finished job returns False and changes nothing."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)
        assert job.cancel() is False

    async def test_cancel_error_not_treated_as_failure(self):
        """CancelledError is caught in its own branch, not the general Exception one."""
        registry = JobRegistry()
        started = asyncio.Event()

        async def work(job):
            started.set()
            await asyncio.sleep(10)

        job = registry.submit(tool="test", work=work)
        await started.wait()
        job.cancel()
        await _wait_for(job)

        assert job.status == JobStatus.CANCELLED
        assert job.error is None


# ---------------------------------------------------------------------------
# Event value class
# ---------------------------------------------------------------------------

class TestEvent:
    def test_to_dict_is_json_serializable(self):
        """Event.to_dict() can be JSON-encoded."""
        event = Event(type="progress", data={"step": 1})
        payload = json.dumps(event.to_dict())
        parsed = json.loads(payload)

        assert parsed["type"] == "progress"
        assert parsed["data"] == {"step": 1}
        assert "timestamp" in parsed

    def test_default_data_is_empty_dict(self):
        """An event created without data gets an empty dict."""
        event = Event(type="cancelled")
        assert event.data == {}

    def test_timestamp_defaulted(self):
        """An event gets a timestamp automatically."""
        event = Event(type="x")
        assert event.timestamp is not None


# ---------------------------------------------------------------------------
# Job snapshot
# ---------------------------------------------------------------------------

class TestSnapshot:
    async def test_snapshot_after_success(self):
        """The snapshot of a finished job shows status, result and timestamps."""
        registry = JobRegistry()

        async def work(job):
            return {"total": 3}

        job = registry.submit(tool="my_tool", work=work)
        await _wait_for(job)
        snap = job.snapshot()

        assert snap["id"] == job.id
        assert snap["tool"] == "my_tool"
        assert snap["status"] == "succeeded"
        assert snap["result"] == {"total": 3}
        assert snap["error"] is None
        assert snap["created_at"] is not None
        assert snap["started_at"] is not None
        assert snap["finished_at"] is not None

    async def test_snapshot_after_failure(self):
        """The snapshot of a failed job shows the error."""
        registry = JobRegistry()

        async def work(job):
            raise RuntimeError("oh no")

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)
        snap = job.snapshot()

        assert snap["status"] == "failed"
        assert snap["error"] == "oh no"
        assert snap["result"] is None

    async def test_snapshot_is_json_serializable(self):
        """snapshot() can be JSON-encoded."""
        registry = JobRegistry()

        async def work(job):
            return {"nested": [1, 2, 3]}

        job = registry.submit(tool="test", work=work)
        await _wait_for(job)
        payload = json.dumps(job.snapshot())
        assert isinstance(payload, str)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

class TestRegistry:
    async def test_get_returns_submitted_job(self):
        """get() returns a submitted job by id."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="test", work=work)
        assert registry.get(job.id) is job

    async def test_get_unknown_returns_none(self):
        """get() returns None for an unknown id."""
        assert JobRegistry().get("no-such-id") is None

    async def test_list_jobs_returns_all(self):
        """list_jobs() returns every submitted job."""
        registry = JobRegistry()

        async def work(job):
            return None

        j1 = registry.submit(tool="a", work=work)
        j2 = registry.submit(tool="b", work=work)

        jobs = registry.list_jobs()
        assert j1 in jobs
        assert j2 in jobs
        assert len(jobs) == 2

    async def test_submitted_jobs_have_unique_ids(self):
        """Every submitted job gets a different id."""
        registry = JobRegistry()

        async def work(job):
            return None

        ids = {registry.submit(tool="x", work=work).id for _ in range(10)}
        assert len(ids) == 10


# ---------------------------------------------------------------------------
# Who started it, and the on_finish hook
# ---------------------------------------------------------------------------

class TestUserAndOnFinish:
    async def test_user_is_none_outside_a_request(self):
        """With no request context (scripts, unit tests) the job has no user."""
        registry = JobRegistry()

        async def work(job):
            return None

        job = registry.submit(tool="t", work=work)
        assert job.user is None
        assert job.snapshot()["user"] is None

    async def test_records_request_user_and_reports_job_id(self):
        """Inside a request the job takes its user, and the request learns the job id."""
        from elearning_shared.request_context import RequestInfo, current_request

        registry = JobRegistry()
        info = RequestInfo(user="EXAMPLE\jdoe")
        token = current_request.set(info)
        try:
            async def work(job):
                return None

            job = registry.submit(tool="t", work=work)
        finally:
            current_request.reset(token)

        assert job.user == "EXAMPLE\jdoe"
        assert job.snapshot()["user"] == "EXAMPLE\jdoe"
        assert info.job_ids == [job.id]

    @pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled"])
    async def test_on_finish_sees_terminal_status(self, outcome):
        """on_finish runs once per job, after its status is final."""
        seen = []

        async def on_finish(job):
            seen.append((job.status, job.finished_at is not None))

        registry = JobRegistry(on_finish=on_finish)
        gate = asyncio.Event()

        async def work(job):
            if outcome == "failed":
                raise RuntimeError("boom")
            if outcome == "cancelled":
                await gate.wait()
            return 1

        job = registry.submit(tool="t", work=work)
        if outcome == "cancelled":
            await asyncio.sleep(0)
            job.cancel()
        await _wait_for(job)

        assert seen == [(JobStatus(outcome), True)]

    async def test_failing_on_finish_does_not_affect_job(self):
        """An exception in on_finish is logged; the job still ends SUCCEEDED and its stream closes."""
        async def on_finish(job):
            raise RuntimeError("log unavailable")

        registry = JobRegistry(on_finish=on_finish)

        async def work(job):
            return "done"

        job = registry.submit(tool="t", work=work)
        events = [e.type async for e in job.stream()]
        await _wait_for(job)

        assert job.status == JobStatus.SUCCEEDED
        assert events == ["result"]
