"""
FastAPI router for gk_student_activity.

Mounted at ``/api/gk_student_activity``. Same six-endpoint shape as the
other tools, plus a ``GET /terms`` helper that lists only spring terms for
the frontend's dropdown, and ``/parents_file`` (GET/POST/DELETE) for the
stored parent email file (see parents.py). The xlsx download is a single
NoActivity sheet.
"""

from __future__ import annotations

import io
import json
import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.gk_student_activity import parents
from tools.gk_student_activity.orchestration import list_terms, run_gk_student_activity, spring_terms
from tools.gk_student_activity.schemas import (
    GkActivityRequest,
    GkActivityRowResponse,
    JobCreated,
    ParentFileResponse,
    TermResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gk_student_activity", tags=["gk_student_activity"])

REPORT_COLUMNS = [
    "sortable_name", "sis_user_id", "email", "sis_course_id", "course_name",
    "mom_email", "dad_email", "guardian_email",
]
REPORT_HEADER_LABELS = {
    "sortable_name": "Name", "sis_user_id": "SIS User ID", "email": "Email",
    "sis_course_id": "SIS Course ID", "course_name": "Course Name",
    "mom_email": "Mom Email", "dad_email": "Dad Email", "guardian_email": "Legal Guardian Email",
}
SHEET_NAME = "NoActivity"


@router.get("/terms", response_model=list[TermResponse])
async def get_terms(
    account_id: int | None = None,
    canvas: CanvasClient = Depends(get_canvas),
) -> list[dict]:
    """List the account's spring enrollment terms, newest first, for the frontend dropdown."""
    resolved_account_id = account_id or settings.canvas_account_id
    terms = spring_terms(await list_terms(canvas, account_id=resolved_account_id))
    return [
        {"id": t["id"], "name": t.get("name", str(t["id"])), "start_at": t.get("start_at"), "end_at": t.get("end_at")}
        for t in terms
    ]


# --- Stored parent email file (declared before /{job_id} so the paths don't collide)

@router.get("/parents_file", response_model=ParentFileResponse | None)
async def get_parents_file() -> dict | None:
    """Describe the stored parent email file, or null if none has been uploaded."""
    try:
        stored = parents.info()
    except parents.ParentFileError as e:
        raise HTTPException(status_code=422, detail=f"The stored file can't be read: {e}") from e
    return asdict(stored) if stored else None


@router.post("/parents_file", response_model=ParentFileResponse)
async def upload_parents_file(file: UploadFile = File(...)) -> dict:
    """Validate and store a parent email file (.xlsx or .csv), replacing any earlier one. 422 if unusable."""
    data = await file.read()
    try:
        stored = parents.save(data, file.filename or "parents.xlsx")
    except parents.ParentFileError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    logger.info("gk_student_activity parent file stored: %s (%d students)", stored.filename, stored.student_count)
    return asdict(stored)


@router.delete("/parents_file")
async def delete_parents_file() -> dict:
    """Remove the stored parent email file. Succeeds even if there wasn't one."""
    return {"deleted": parents.delete()}


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: GkActivityRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate the request (Pydantic does this) and start a background report job; returns its id."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Run the pipeline for this job. A term or account-level error fails the job; per-course errors don't."""
        return await run_gk_student_activity(job, request_data, canvas=canvas)

    job = registry.submit(tool="gk_student_activity", work=work)
    logger.info("gk_student_activity job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running job to stop. 404 if unknown, 409 if it already finished."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(status_code=409, detail=f"Job cannot be cancelled (status: {job.status.value})")
    return {"job_id": job_id, "message": "Cancellation requested."}


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Return the job's status snapshot, with the row list replaced by ``row_count``."""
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
    """Stream the job's events (start/progress/warning/result/error/cancelled) as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Yield each job event as one SSE ``data:`` line."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows", response_model=list[GkActivityRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the finished report rows as JSON for the results table. 409 until the job has succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Build and send the Excel workbook for a finished job. 409 until the job has succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")

    buffer = io.BytesIO()
    _write_xlsx_to_buffer((job.result or {}).get("rows", []), buffer)
    buffer.seek(0)

    filename = f"gk_student_activity_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write the rows to a single NoActivity sheet with friendly headers and auto-sized columns."""
    import pandas as pd

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS).rename(columns=REPORT_HEADER_LABELS)
    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name=SHEET_NAME, index=False)
        worksheet = writer.sheets[SHEET_NAME]
        for i, col in enumerate(df.columns):
            max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0) if not df.empty else len(str(col))
            worksheet.set_column(i, i, min(max_len + 2, 50))
