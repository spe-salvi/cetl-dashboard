"""
FastAPI router for download_course_content.

Mounted at ``/api/download_course_content``. Same job/SSE shape as
every other tool in this migration:

  - ``POST ""``                 — start an export run (optional term_id override)
  - ``GET /{job_id}``           — status snapshot
  - ``GET /{job_id}/stream``    — SSE progress
  - ``GET /{job_id}/courses``   — completed per-course results as JSON
  - ``GET /{job_id}/download``  — the encrypted archive
  - ``DELETE /{job_id}``        — cancel (and force-cleanup that job's temp dir)

There is deliberately no ``env`` field here — see config.py's module
docstring for why this tool uses the shared, process-wide CANVAS_ENV
switch rather than a per-request toggle.

See orchestration.py's module docstring for the temp-directory /
cleanup design this router's download and cancel routes implement.
The archive's location on disk comes from ``workspaces``, never from
the job result, so no server path is ever sent to the browser.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job, JobRegistry, JobStatus

from tools.download_course_content import workspaces
from tools.download_course_content.orchestration import run_download_course_content
from tools.download_course_content.schemas import CourseResultOut, JobCreated, StartRunIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/download_course_content", tags=["download_course_content"])


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    body: StartRunIn,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start an export run for the given (or default) term. Submits a background job; poll/stream by job_id for progress."""

    async def work(job: Job):
        """The background job body: runs the whole export for this request."""
        return await run_download_course_content(
            job, body.term_id, canvas=canvas, account_id=shared_settings.canvas_account_id,
        )

    job = registry.submit(tool="download_course_content", work=work)
    logger.info("download_course_content job %s created: term_id=%s", job.id, body.term_id)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """
    Cancel a running job, or discard a finished job's archive. A running
    job deletes its own temp folder as it unwinds; a finished one has its
    folder removed here. Also the way to reclaim disk space for an
    archive that will never be downloaded.
    """
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    was_running = job.status in (JobStatus.PENDING, JobStatus.RUNNING)
    cancelled = job.cancel()
    workspaces.cleanup(job_id)

    if was_running and not cancelled:
        raise HTTPException(
            status_code=409,
            detail=f"Job cannot be cancelled (status: {job.status.value})",
        )
    return {"job_id": job_id, "message": "Cancellation requested; temp files cleaned up."}


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Return the job's current status and, once finished, its result summary."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.snapshot()


@router.get("/{job_id}/stream")
async def stream_progress(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Stream the job's progress events to the browser as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Format each job event as one SSE ``data:`` frame."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _require_succeeded(registry: JobRegistry, job_id: str) -> Job:
    """Fetch a job for a results endpoint: 404 if unknown, 409 if it hasn't finished successfully."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return job


@router.get("/{job_id}/courses", response_model=list[CourseResultOut])
async def get_courses(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the completed run's per-course results as JSON."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("courses", [])


@router.get("/{job_id}/download")
async def download_archive(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> FileResponse:
    """
    Stream the completed run's encrypted archive, then delete the job's
    temp folder in the background once it has been sent. The archive can
    therefore be downloaded only once; a second try gets 410.
    """
    job = _require_succeeded(registry, job_id)
    result = job.result or {}
    filename = result.get("archive_filename")
    if not result.get("has_archive") or not filename:
        raise HTTPException(
            status_code=409,
            detail="No archive was produced for this run (no courses succeeded).",
        )

    job_dir = workspaces.get(job_id)
    path = job_dir / filename if job_dir is not None else None
    if path is None or not path.exists():
        raise HTTPException(status_code=410, detail="Archive no longer exists on disk (already cleaned up).")

    background = BackgroundTasks()
    background.add_task(workspaces.cleanup, job_id)

    return FileResponse(
        path=path,
        media_type="application/zip",
        filename=filename,
        background=background,
    )
