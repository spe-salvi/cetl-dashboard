"""
FastAPI router for gradebook_export.

Mounted at ``/api/gradebook_export``. Endpoints:

  - ``GET /config``       — reports auto_login_available
  - ``POST ""``            — start an export run
  - ``GET /{job_id}``      — status snapshot
  - ``GET /{job_id}/stream`` — SSE progress
  - ``GET /{job_id}/download`` — the encrypted archive
  - ``DELETE /{job_id}``   — cancel (and force-cleanup that job's temp dir)

Static process-wide ``CANVAS_ENV`` (base URL / Bearer token resolved
from the shared ``elearning_shared.config.settings``, same as
``download_course_content``/``delete_inactive``) — no per-request
``env`` field. Unlike ``download_course_content``, this tool does not
use the shared ``get_canvas`` DI (its pipeline is sync/thread-pool, not
the shared async client) — it builds its own
``tools.gradebook_export.canvas_client.CanvasClient`` per run, seeded
with a web session from an automatic login (see ``web_login.py``/
``orchestration.py``).
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from api.dependencies import get_job_registry
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job, JobRegistry, JobStatus

from elearning_shared import web_login
from tools.gradebook_export.config import settings as tool_settings
from tools.gradebook_export.orchestration import run_gradebook_export
from tools.gradebook_export.schemas import CourseResultOut, JobCreated, StartRunIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gradebook_export", tags=["gradebook_export"])


@router.get("/config")
async def get_config() -> dict:
    """Expose whether the backdoor login credentials are in .env, so the frontend can warn before a run that can't log in."""
    return {"auto_login_available": web_login.auto_login_available()}


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    body: StartRunIn,
    registry: JobRegistry = Depends(get_job_registry),
) -> JobCreated:
    """Start a gradebook export run. Returns immediately with a job_id; poll/stream by job_id for progress."""
    # The password is passed separately so it never travels with request_data.
    request_data = body.model_dump(mode="json", exclude={"archive_password"})
    archive_password = body.archive_password

    async def work(job: Job):
        return await run_gradebook_export(
            job, request_data,
            account_id=shared_settings.canvas_account_id,
            base_url=shared_settings.canvas_base_url,
            api_token=shared_settings.canvas_token,
            archive_password=archive_password,
        )

    job = registry.submit(tool="gradebook_export", work=work)
    logger.info("gradebook_export job %s created: term_id=%s", job.id, body.term_id)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Request cancellation of a running job, and force-cleanup its temp working directory regardless of outcome."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    was_running = job.status in (JobStatus.PENDING, JobStatus.RUNNING)
    cancelled = job.cancel()
    _cleanup_job_dir(job)

    if was_running and not cancelled:
        raise HTTPException(
            status_code=409,
            detail=f"Job cannot be cancelled (status: {job.status.value})",
        )
    return {"job_id": job_id, "message": "Cancellation requested; temp files cleaned up."}


@router.get("/{job_id}")
async def get_job(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Return a job's status snapshot (status, timestamps, result, error) with the internal job_dir hidden."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict) and "courses" in result:
        snap["result"] = _public_result(result)
    return snap


def _public_result(result: dict) -> dict:
    """Return a copy of a run result without ``job_dir``, the server temp path that is internal-only and never shown to clients."""
    public = dict(result)
    public.pop("job_dir", None)
    return public


@router.get("/{job_id}/stream")
async def stream_progress(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """Stream a job's events (start, progress, warning, then result/error/cancelled) as Server-Sent Events for the progress panel."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Relay each job event as one SSE ``data:`` frame, with the internal job_dir removed from the final result."""
        async for event in job.stream():
            payload = event.to_dict()
            result = payload.get("data", {}).get("result")
            if isinstance(result, dict) and "job_dir" in result:
                # Copy: the event shares this dict with job.result, which the cleanup routes still need.
                payload["data"] = {**payload["data"], "result": _public_result(result)}
            yield f"data: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _require_succeeded(registry: JobRegistry, job_id: str) -> Job:
    """Look up a job for the courses/download routes: 404 if unknown, 409 if it hasn't finished successfully."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return job


@router.get("/{job_id}/courses", response_model=list[CourseResultOut])
async def get_courses(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> list[dict]:
    """Return the completed run's per-course results as JSON."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("courses", [])


@router.get("/{job_id}/download")
async def download_archive(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> FileResponse:
    """Stream the completed run's encrypted archive, then delete the job's temp working directory as a background task once fully sent."""
    job = _require_succeeded(registry, job_id)
    result = job.result or {}
    archive_path = result.get("archive_path")
    if not archive_path:
        raise HTTPException(status_code=409, detail="No archive was produced for this run (no courses succeeded).")

    path = Path(archive_path)
    if not path.exists():
        raise HTTPException(status_code=410, detail="Archive no longer exists on disk (already cleaned up).")

    background = BackgroundTasks()
    background.add_task(_cleanup_job_dir, job)

    return FileResponse(
        path=path,
        media_type="application/zip",
        filename=path.name,
        headers={"Content-Disposition": f'attachment; filename="{path.name}"'},
        background=background,
    )


def _cleanup_job_dir(job: Job) -> None:
    """Best-effort removal of a job's temp working directory (the archive). Safe to call more than once."""
    result = job.result or {}
    job_dir = result.get("job_dir")
    if job_dir:
        shutil.rmtree(job_dir, ignore_errors=True)
        result["job_dir"] = None
