"""
FastAPI router for ms_lti_report.

Mounted at ``/api/ms_lti_report``. Same six-endpoint shape as the other
tools; xlsx download, one sheet.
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

from tools.ms_lti_report.config import settings as tool_settings
from tools.ms_lti_report.orchestration import run_ms_lti_report
from tools.ms_lti_report.schemas import JobCreated, MsLtiRequest, MsLtiRowResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ms_lti_report", tags=["ms_lti_report"])


@router.get("/config")
async def get_config() -> dict:
    """Non-sensitive config the frontend needs at startup: whether beta is configured."""
    beta_configured = True
    try:
        tool_settings.canvas_base_url_beta
        tool_settings.canvas_token_beta
    except Exception:
        beta_configured = False
    return {"beta_configured": beta_configured}


@router.post("", response_model=JobCreated, status_code=202)
async def start_scan(
    request: MsLtiRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate the scan request, submit the scan as a background job, and return its id."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Job body: run the full scan with the request captured above."""
        return await run_ms_lti_report(job, request_data, canvas=canvas)

    job = registry.submit(tool="ms_lti_report", work=work)
    logger.info("ms_lti_report job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_scan(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running scan to stop; 404 if the job is unknown, 409 if it already finished."""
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
    """Return a job's status snapshot, with the row list swapped for a `row_count` to keep it small."""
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
    """Stream the job's progress events to the browser as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Turn each job event into one SSE `data:` frame."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows", response_model=list[MsLtiRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return a finished job's full row list as JSON; 409 until the job has succeeded."""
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
    """Build and send the finished job's rows as a one-sheet Excel file; 409 until the job has succeeded."""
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

    filename = f"ms_lti_report_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write rows to an `MS LTI Usage` sheet with `sis_course_id`/`type_name` headers and auto-sized columns."""
    import pandas as pd

    columns = ["course_id", "type_name"]
    header_labels = {"course_id": "sis_course_id", "type_name": "type_name"}

    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    df = df.rename(columns=header_labels)

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="MS LTI Usage", index=False)
        worksheet = writer.sheets["MS LTI Usage"]
        for i, col in enumerate(df.columns):
            if df.empty:
                max_len = len(str(col))
            else:
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 60))
