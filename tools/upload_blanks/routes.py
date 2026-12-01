"""
FastAPI router for upload_blanks, mounted at ``/api/upload_blanks``.

Picker and preview endpoints answer directly (they only read Canvas):

  - ``GET  /terms``                                term dropdown
  - ``GET  /courses?query=&term_id=``              course search
  - ``GET  /courses/{course_id}/assignments?query=``
  - ``GET  /courses/{course_id}/students?query=``
  - ``POST /preview``                              who would get a blank

The upload itself is a background job with the usual endpoints:
``POST ""`` (starts it; **writes to Canvas**), ``GET /{job_id}``,
``GET /{job_id}/stream``, ``GET /{job_id}/rows``, ``GET /{job_id}/download``
and ``DELETE /{job_id}``.
"""

from __future__ import annotations

import io
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.upload_blanks.exceptions import PlanError, SearchError
from tools.upload_blanks.orchestration import run_upload_blanks
from tools.upload_blanks.schemas import (
    AssignmentSearchOut,
    CourseSearchOut,
    JobCreated,
    PreviewOut,
    PreviewRequest,
    ResultRowOut,
    StudentSearchOut,
    TermOut,
    UploadRequest,
)
from tools.upload_blanks.service import UploadBlanksService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/upload_blanks", tags=["upload_blanks"])


def _service(canvas: CanvasClient) -> UploadBlanksService:
    """The lookup service for the dashboard's configured account."""
    return UploadBlanksService(canvas, account_id=settings.canvas_account_id)


async def _answer(call):
    """Run a lookup, turning a bad query into a 422 and a Canvas failure into a 502 with Canvas's reason."""
    try:
        return await call
    except (SearchError, PlanError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CanvasApiError as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="Not found in Canvas.") from exc
        raise HTTPException(status_code=502, detail=f"Canvas error: {exc}") from exc


@router.get("/terms", response_model=list[TermOut])
async def list_terms(canvas: CanvasClient = Depends(get_canvas)) -> list[dict]:
    """The account's terms, newest first, for the term dropdown."""
    return await _answer(_service(canvas).list_terms())


@router.get("/courses", response_model=CourseSearchOut)
async def search_courses(
    query: str, term_id: int | None = None, canvas: CanvasClient = Depends(get_canvas),
) -> dict:
    """Find a course by Canvas ID, SIS ID, course code or name, optionally within one term."""
    return await _answer(_service(canvas).search_courses(query, term_id))


@router.get("/courses/{course_id}/assignments", response_model=AssignmentSearchOut)
async def search_assignments(
    course_id: int, query: str = "", canvas: CanvasClient = Depends(get_canvas),
) -> dict:
    """Fuzzy-search one course's assignments; a blank query lists them all."""
    return await _answer(_service(canvas).search_assignments(course_id, query))


@router.get("/courses/{course_id}/students", response_model=StudentSearchOut)
async def search_students(
    course_id: int, query: str = "", canvas: CanvasClient = Depends(get_canvas),
) -> dict:
    """Fuzzy-search one course's active students; a blank query lists them all."""
    return await _answer(_service(canvas).search_students(course_id, query))


@router.post("/preview", response_model=PreviewOut)
async def preview(request: PreviewRequest, canvas: CanvasClient = Depends(get_canvas)) -> dict:
    """Who would get a blank right now, who already submitted, and who is omitted. Changes nothing."""
    return await _answer(_service(canvas).build_plan(
        request.course_id, request.assignment_id, set(request.omit_ids),
    ))


@router.post("", response_model=JobCreated, status_code=202)
async def start_upload(
    request: UploadRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """
    Start uploading blanks as a background job. **Writes to Canvas**: each
    previewed student who still needs one gets a blank PDF submission.
    """
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The job body: re-plan and upload in the background."""
        return await run_upload_blanks(job, request_data, canvas=canvas)

    job = registry.submit(tool="upload_blanks", work=work)
    logger.info(
        "upload_blanks job %s created: course=%s assignment=%s students=%d omitted=%d",
        job.id, request.course_id, request.assignment_id, len(request.student_ids), len(request.omit_ids),
    )
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_upload(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Stop a running upload. Blanks already submitted stay submitted."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(status_code=409, detail=f"Job cannot be cancelled (status: {job.status.value})")
    return {"job_id": job_id, "message": "Cancellation requested."}


@router.get("/{job_id}")
async def get_job(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """The job's status and summary, with the row list swapped for a row count."""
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
    """The job's progress events, live, as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Turn each job event into one SSE ``data:`` line."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _finished(registry: JobRegistry, job_id: str):
    """The job, if it exists and finished successfully; otherwise a 404 or 409."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return job


@router.get("/{job_id}/rows", response_model=list[ResultRowOut])
async def get_rows(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> list[dict]:
    """One result row per student once the upload has finished."""
    return (_finished(registry, job_id).result or {}).get("rows", [])


XLSX_COLUMNS = ["student_id", "sortable_name", "sis_user_id", "login_id", "status", "detail", "submitted_at"]
XLSX_HEADER_LABELS = {
    "student_id": "Canvas User ID", "sortable_name": "Student", "sis_user_id": "SIS ID",
    "login_id": "Login", "status": "Status", "detail": "Detail", "submitted_at": "Submitted At",
}
SHEET_NAME = "Upload Results"


@router.get("/{job_id}/download")
async def download_report(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """The finished upload's results as an Excel file."""
    rows = (_finished(registry, job_id).result or {}).get("rows", [])
    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, buffer)
    buffer.seek(0)
    filename = f"upload_blanks_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write the result rows into a one-sheet Excel workbook in ``buffer``."""
    import pandas as pd

    df = pd.DataFrame(rows, columns=XLSX_COLUMNS) if rows else pd.DataFrame(columns=XLSX_COLUMNS)
    df = df.rename(columns=XLSX_HEADER_LABELS)
    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name=SHEET_NAME, index=False)
        worksheet = writer.sheets[SHEET_NAME]
        for i, col in enumerate(df.columns):
            width = len(str(col)) if df.empty else max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(width + 2, 50))
