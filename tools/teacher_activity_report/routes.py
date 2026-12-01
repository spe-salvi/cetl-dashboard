"""
FastAPI router for teacher_activity_report.

Mounted at ``/api/teacher_activity_report``. Same six-endpoint shape as
the other tools (start, cancel, status, stream, rows, download), plus a ``GET /config`` helper the frontend uses to know
whether the automatic Canvas login is configured in ``.env`` (so it can
warn before a run that can't log in). No ``GET /terms`` helper here — unlike every other tool, this one
doesn't have a stable async ``CanvasClient`` wired up via dependency
injection (its own sync client is built per-request, with a
per-request-selectable live/beta base URL), so term lookup isn't
free the way it is elsewhere; the term id is entered directly.
"""

from __future__ import annotations

import io
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_job_registry
from elearning_shared.jobs import JobRegistry, JobStatus

from elearning_shared import web_login
from tools.teacher_activity_report.orchestration import run_teacher_activity_report
from tools.teacher_activity_report.schemas import JobCreated, TeacherActivityRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/teacher_activity_report", tags=["teacher_activity_report"])

REPORT_COLUMNS = [
    "SIS Course ID", "Course Name", "Teacher Name", "Student Name", "Current Score",
    "Last Student Interaction", "Ungraded Assignments",
    "Professor Comment Count", "Last Professor Comment", "Last Commented Assignment",
]


@router.get("/config")
async def get_config() -> dict:
    """Expose whether the backdoor login credentials are in .env, so the frontend can warn before a run that can't log in."""
    return {"auto_login_available": web_login.auto_login_available()}


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: TeacherActivityRequest,
    registry: JobRegistry = Depends(get_job_registry),
) -> JobCreated:
    """Start a report run in the background and return its job id (202). The form's POST lands here."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The job body the registry runs: the full report pipeline for this request."""
        # A missing/expired session cookie (ValueError, ScrapingError) and
        # any Canvas API failure propagate naturally — the job registry
        # catches them, marks the job FAILED, and records the message,
        # same as every other tool.
        return await run_teacher_activity_report(job, request_data)

    job = registry.submit(tool="teacher_activity_report", work=work)
    logger.info("teacher_activity_report job %s created: term=%s env=%s", job.id, request_data.get("term_id"), request_data.get("env"))
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Ask a running job to stop (the Abort button). 404 if unknown, 409 if it already finished."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(status_code=409, detail=f"Job cannot be cancelled (status: {job.status.value})")
    return {"job_id": job_id, "message": "Cancellation requested."}


@router.get("/{job_id}")
async def get_job(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Return a job's status snapshot, with the row list replaced by `row_count` to keep it small."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict) and "rows" in result:
        result = dict(result)
        result["row_count"] = len(result.pop("rows"))
        snap["result"] = result
    return snap


@router.get("/{job_id}/stream")
async def stream_progress(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """Stream the job's events (start, progress, warning, result/error/cancelled) as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Format each job event as one SSE `data:` frame."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows")
async def get_rows(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> list[dict]:
    """Return a finished job's report rows for the results table. 409 until the job has succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/download")
async def download_report(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """Send a finished job's rows as a one-sheet Excel file. 409 until the job has succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")

    rows = (job.result or {}).get("rows", [])

    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, buffer)
    buffer.seek(0)

    filename = f"teacher_activity_report_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write the rows to a "Teacher Activity" sheet with fixed REPORT_COLUMNS headers and columns widened to fit (max 50)."""
    import pandas as pd

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS) if rows else pd.DataFrame(columns=REPORT_COLUMNS)

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="Teacher Activity", index=False)
        worksheet = writer.sheets["Teacher Activity"]
        for i, col in enumerate(df.columns):
            max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0) if not df.empty else len(str(col))
            worksheet.set_column(i, i, min(max_len + 2, 50))
