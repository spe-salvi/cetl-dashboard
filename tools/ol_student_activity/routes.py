"""
FastAPI router for ol_student_activity.

Mounted at ``/api/ol_student_activity``. Same six-endpoint shape as the
other tools, plus a ``GET /terms`` helper for the frontend's term
dropdown. The xlsx download writes up to three sheets — UndergradActivity,
GradActivity, FilteredAssignments — matching the reference tool's own
multi-sheet workbook layout, including the red highlight on a failing
student's score cell.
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

from tools.ol_student_activity.orchestration import list_terms, run_ol_student_activity
from tools.ol_student_activity.schemas import (
    ActivityReportRequest,
    ActivityRowResponse,
    JobCreated,
    TermResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ol_student_activity", tags=["ol_student_activity"])

REPORT_COLUMNS = [
    "sortable_name", "sis_user_id", "email", "sis_course_id", "course_name",
    "current_score", "missing", "late", "page_views", "participations",
    "last_pageview", "last_participation",
]
REPORT_HEADER_LABELS = {
    "sortable_name": "Name", "sis_user_id": "SIS User ID", "email": "Email",
    "sis_course_id": "SIS Course ID", "course_name": "Course Name",
    "current_score": "Current Score", "missing": "Missing", "late": "Late",
    "page_views": "Page Views", "participations": "Participations",
    "last_pageview": "Last Page View", "last_participation": "Last Participation",
}
EXCLUSION_COLUMNS = ["sis_course_id", "course_name", "assignment_name", "total_students"]
EXCLUSION_HEADER_LABELS = {
    "sis_course_id": "SIS Course ID", "course_name": "Course Name",
    "assignment_name": "Assignment", "total_students": "Total Students",
}


@router.get("/terms", response_model=list[TermResponse])
async def get_terms(
    account_id: int | None = None,
    canvas: CanvasClient = Depends(get_canvas),
) -> list[dict]:
    """List every enrollment term for the account, for a frontend dropdown."""
    resolved_account_id = account_id or settings.canvas_account_id
    terms = await list_terms(canvas, account_id=resolved_account_id)
    return [
        {"id": t["id"], "name": t.get("name", str(t["id"])), "start_at": t.get("start_at"), "end_at": t.get("end_at")}
        for t in terms
    ]


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: ActivityReportRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate the request (Pydantic does this) and start a background report job; returns its id."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Run the pipeline for this job. A term or account-level error fails the job; per-course errors don't."""
        return await run_ol_student_activity(job, request_data, canvas=canvas)

    job = registry.submit(tool="ol_student_activity", work=work)
    logger.info("ol_student_activity job %s created: %s", job.id, request_data)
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
    """Return the job's status snapshot, with the (possibly large) row list replaced by ``row_count``."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict) and "rows" in result:
        result = dict(result)
        result["row_count"] = len(result.pop("rows"))
        result.pop("exclusions", None)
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


@router.get("/{job_id}/rows", response_model=list[ActivityRowResponse])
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

    result = job.result or {}
    rows = result.get("rows", [])
    exclusions = result.get("exclusions", [])

    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, exclusions, buffer)
    buffer.seek(0)

    filename = f"ol_student_activity_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], exclusions: list[dict], buffer: io.BytesIO) -> None:
    """Write the workbook: UndergradActivity and GradActivity always, FilteredAssignments only if there are exclusions."""
    import pandas as pd

    undergrad_rows = [r for r in rows if r.get("level") == "undergrad"]
    grad_rows = [r for r in rows if r.get("level") == "grad"]

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        workbook = writer.book
        failing_fmt = workbook.add_format({"bg_color": "#FFCCCC"})

        _write_report_sheet(writer, undergrad_rows, "UndergradActivity", failing_fmt)
        _write_report_sheet(writer, grad_rows, "GradActivity", failing_fmt)

        if exclusions:
            df = pd.DataFrame(exclusions, columns=EXCLUSION_COLUMNS).rename(columns=EXCLUSION_HEADER_LABELS)
            df.to_excel(writer, sheet_name="FilteredAssignments", index=False)
            worksheet = writer.sheets["FilteredAssignments"]
            for i, col in enumerate(df.columns):
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0) if not df.empty else len(str(col))
                worksheet.set_column(i, i, min(max_len + 2, 50))


def _write_report_sheet(writer, rows: list[dict], sheet_name: str, failing_fmt) -> None:
    """Write one level's rows with friendly headers and auto-sized columns, then re-write failing students' score cells in red."""
    import pandas as pd

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS) if rows else pd.DataFrame(columns=REPORT_COLUMNS)
    failing_flags = [bool(r.get("failing")) for r in rows]
    df = df.rename(columns=REPORT_HEADER_LABELS)

    df.to_excel(writer, sheet_name=sheet_name, index=False)
    worksheet = writer.sheets[sheet_name]

    for i, col in enumerate(df.columns):
        max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0) if not df.empty else len(str(col))
        worksheet.set_column(i, i, min(max_len + 2, 50))

    if "current_score" in REPORT_COLUMNS:
        score_col_idx = REPORT_COLUMNS.index("current_score")
        for row_idx, is_failing in enumerate(failing_flags, start=1):  # +1 for header row
            if is_failing:
                worksheet.write(row_idx, score_col_idx, rows[row_idx - 1].get("current_score"), failing_fmt)
