"""
FastAPI router for tii_clarity_courses.

Mounted at ``/api/tii_clarity_courses``. Same six-endpoint shape as the
other tools; xlsx download, one sheet, matching the reference's
assignmentIds/sisCourseIds/assignmentNames/clarityType column shape.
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

from tools.tii_clarity_courses.config import settings as tool_settings
from tools.tii_clarity_courses.orchestration import run_tii_clarity_courses
from tools.tii_clarity_courses.schemas import AssignmentRowResponse, JobCreated, TiiClarityRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tii_clarity_courses", tags=["tii_clarity_courses"])


@router.get("/config")
async def get_config() -> dict:
    """Non-sensitive config the frontend needs at startup: the default term list."""
    return {"default_terms": tool_settings.terms}


@router.post("", response_model=JobCreated, status_code=202)
async def start_scan(
    request: TiiClarityRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start a scan in the background and return its job id right away (202)."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The background job body: run the full scan with the injected Canvas client."""
        return await run_tii_clarity_courses(job, request_data, canvas=canvas)

    job = registry.submit(tool="tii_clarity_courses", work=work)
    logger.info("tii_clarity_courses job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_scan(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running scan to stop; 404 for an unknown job, 409 if it already finished."""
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
    """Return the job's status snapshot, with the row list shrunk to a row_count."""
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
    """Stream the job's events (start, progress, warning, result/error/cancelled) as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Format each job event as one SSE `data:` line."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows", response_model=list[AssignmentRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the matching assignment rows once the scan has succeeded (409 before then)."""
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
    """Send the finished scan's rows as an Excel file (409 until the scan has succeeded)."""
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

    filename = f"tii_clarity_courses_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """
    Write rows to one-sheet xlsx with the reference tool's camelCase headers
    and fitted column widths. The course and assignment URLs go in two extra
    columns after the reference four, as plain text rather than hyperlinks.
    """
    import pandas as pd

    columns = [
        "assignment_id", "course_id", "assignment_name", "clarity_type",
        "course_url", "assignment_url",
    ]
    header_labels = {
        "assignment_id": "assignmentIds",
        "course_id": "sisCourseIds",
        "assignment_name": "assignmentNames",
        "clarity_type": "clarityType",
        "course_url": "courseUrl",
        "assignment_url": "assignmentUrl",
    }

    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    df = df.rename(columns=header_labels)

    # xlsxwriter turns URL-looking strings into hyperlinks by default; keep them text.
    with pd.ExcelWriter(
        buffer, engine="xlsxwriter",
        engine_kwargs={"options": {"strings_to_urls": False}},
    ) as writer:
        df.to_excel(writer, sheet_name="TII Clarity Assignments", index=False)
        worksheet = writer.sheets["TII Clarity Assignments"]
        for i, col in enumerate(df.columns):
            if df.empty:
                max_len = len(str(col))
            else:
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 60))
