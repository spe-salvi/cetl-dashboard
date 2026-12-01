"""
FastAPI router for publish_courses.

Mounted at ``/api/publish_courses``. Same six-endpoint shape as the other
tools, plus a ``GET /terms`` helper endpoint so the frontend can populate a
term dropdown without the user needing to know a term's numeric id ahead of
time. xlsx download works identically for a real run and a dry-run preview
— both produce the same ``rows`` shape, just with DRY_RUN vs. SUCCESS/
SKIPPED/FAILED statuses.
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
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.publish_courses.orchestration import run_publish_courses
from tools.publish_courses.schemas import (
    CourseOutcomeResponse,
    JobCreated,
    PublishRequest,
    TermResponse,
)
from tools.publish_courses.service import PublishCoursesService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/publish_courses", tags=["publish_courses"])


@router.get("/terms", response_model=list[TermResponse])
async def list_terms(
    account_id: int | None = None,
    canvas: CanvasClient = Depends(get_canvas),
) -> list[dict]:
    """List every enrollment term for the account, for a frontend dropdown."""
    resolved_account_id = account_id or settings.canvas_account_id
    svc = PublishCoursesService(canvas, account_id=resolved_account_id)
    terms = await svc.list_terms()
    return [
        {
            "id": t["id"],
            "name": t.get("name", str(t["id"])),
            "start_at": t.get("start_at"),
            "end_at": t.get("end_at"),
        }
        for t in terms
    ]


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: PublishRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Starts a publish/unpublish run as a background job and returns its id right away.

    Unless it's a dry run, the job will change real courses in Canvas.
    """
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The job body: runs the real pipeline in the background for this request."""
        # Errors (bad term, Canvas failures) are caught by the registry, which marks the job FAILED.
        return await run_publish_courses(job, request_data, canvas=canvas)

    job = registry.submit(tool="publish_courses", work=work)
    logger.info("publish_courses job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Asks a running job to stop. Courses it already changed stay changed."""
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
    """Returns the job's status and summary. The row list is swapped for a row count to keep this call small."""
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
    """Sends the job's progress events to the browser live, as Server-Sent Events."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Turns each job event into one SSE `data:` line for the browser."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows", response_model=list[CourseOutcomeResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Returns one result row per course once the job has finished successfully."""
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
    """Sends a finished job's results as an Excel file. Dry runs get "DRYRUN" in the filename."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )

    result = job.result or {}
    rows = result.get("rows", [])
    stats = result.get("stats", {})
    dry_run = bool(stats.get("dry_run"))

    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, buffer, dry_run=dry_run)
    buffer.seek(0)

    tag = "DRYRUN" if dry_run else "run"
    filename = f"publish_courses_{tag}_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


XLSX_COLUMNS = [
    "course_id", "sis_course_id", "name", "previous_state",
    "action", "status", "detail", "timestamp",
]
XLSX_HEADER_LABELS = {
    "course_id": "Canvas ID", "sis_course_id": "SIS Course ID", "name": "Name",
    "previous_state": "Previous State", "action": "Action", "status": "Status",
    "detail": "Detail", "timestamp": "Timestamp",
}
# Excel forbids []:*?/\ in sheet names (max 31 chars), so no slash here.
SHEET_NAME_DRY_RUN = "Dry Run Preview"
SHEET_NAME_RUN = "Publish-Unpublish Results"


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO, *, dry_run: bool) -> None:
    """Writes the result rows into a one-sheet Excel workbook in `buffer`.

    Used by the download route; a dry run gets a "Dry Run Preview" sheet so it isn't mistaken for real results.
    """
    import pandas as pd

    columns = XLSX_COLUMNS
    header_labels = XLSX_HEADER_LABELS
    sheet_name = SHEET_NAME_DRY_RUN if dry_run else SHEET_NAME_RUN

    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    df = df.rename(columns=header_labels)

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
        worksheet = writer.sheets[sheet_name]
        for i, col in enumerate(df.columns):
            if df.empty:
                max_len = len(str(col))
            else:
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 50))
