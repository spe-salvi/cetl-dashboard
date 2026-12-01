"""
FastAPI router for the users-without-SIS-ID report.

Mounted at ``/api/users_without_sis_id``. Same six-endpoint shape as
the other tools; xlsx download is a single sheet.
"""

from __future__ import annotations

import io
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.users_without_sis_id.orchestration import run_users_without_sis_audit
from tools.users_without_sis_id.schemas import AuditRequest, JobCreated, UserRowResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users_without_sis_id", tags=["users_without_sis_id"])


@router.post("", response_model=JobCreated, status_code=202)
async def start_audit(
    request: AuditRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate the form body, submit the report as a background job, and return its id right away."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The job body the registry runs: the full report pipeline for this request."""
        return await run_users_without_sis_audit(job, request_data, canvas=canvas)

    job = registry.submit(tool="users_without_sis_id", work=work)
    logger.info("users_without_sis_id job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_audit(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running job to stop; 409 if it already finished."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(
            status_code=409,
            detail=f"Job cannot be cancelled (status: {job.status.value})",
        )
    return {"job_id": job_id, "message": "Cancellation requested."}


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Return the job's status snapshot, with the row list swapped for a row_count to keep it small."""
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
async def stream_progress(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Stream the job's start/progress/warning/result events to the browser as Server-Sent Events."""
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


@router.get("/{job_id}/rows", response_model=list[UserRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the finished job's user rows as JSON for the results table; 409 until the job succeeds."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Build and send the Excel report for a finished job; 409 until the job succeeds."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )

    rows = (job.result or {}).get("rows", [])
    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, buffer)
    buffer.seek(0)

    filename = f"users_without_sis_id_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write the rows to one "Users Without SIS ID" sheet with friendly headers and auto-sized columns."""
    import pandas as pd

    columns = ["id", "name", "sortable_name", "login_id", "email", "created_at", "last_login"]
    header_labels = {
        "id": "Canvas ID", "name": "Name", "sortable_name": "Sortable Name",
        "login_id": "Login ID", "email": "Email",
        "created_at": "Created At", "last_login": "Last Login",
    }

    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    df = df.rename(columns=header_labels)

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="Users Without SIS ID", index=False)
        worksheet = writer.sheets["Users Without SIS ID"]
        for i, col in enumerate(df.columns):
            if df.empty:
                max_len = len(str(col))
            else:
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 50))
