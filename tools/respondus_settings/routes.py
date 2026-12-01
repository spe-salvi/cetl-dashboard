"""
FastAPI router for the Respondus LockDown Browser settings audit.

Mounted at ``/api/respondus_settings``. Endpoints:

- ``POST /``                — validate request, submit job to registry
- ``DELETE /{job_id}``      — request cancellation
- ``GET /{job_id}``         — status + stats snapshot
- ``GET /{job_id}/stream``  — SSE progress events
- ``GET /{job_id}/rows``    — completed summary rows as JSON (one row
  per course — the errors and items sheets are large and detailed
  enough that they're download-only, not exposed as a JSON endpoint)
- ``GET /{job_id}/download``— Excel file download (Errors/Items/Course Summary)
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

from tools.respondus_settings.orchestration import run_respondus_audit
from tools.respondus_settings.schemas import AuditRequest, JobCreated, SummaryRowResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/respondus_settings", tags=["respondus_settings"])


@router.post("", response_model=JobCreated, status_code=202)
async def start_audit(
    request: AuditRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start an audit job for the requested terms and return its id; the work runs in the background."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Run the audit pipeline inside the job registry."""
        return await run_respondus_audit(job, request_data, canvas=canvas)

    job = registry.submit(tool="respondus_settings", work=work)
    logger.info("Respondus audit job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_audit(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running audit to stop; 404 for an unknown job, 409 if it already finished."""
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
    """Return a JSON snapshot of the job — full sheets collapsed to counts, stats kept in full."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict):
        result = dict(result)
        for key in ("errors", "items", "summary"):
            if key in result:
                result[f"{key}_count"] = len(result.pop(key))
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


@router.get("/{job_id}/rows", response_model=list[SummaryRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the per-course summary rows — the errors/items sheets are download-only."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return (job.result or {}).get("summary", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Generate and stream the three-sheet Excel report (Errors/Items/Course Summary)."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )

    result = job.result or {}
    buffer = io.BytesIO()
    _write_xlsx_to_buffer(result, buffer)
    buffer.seek(0)

    filename = f"respondus_settings_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(result: dict, buffer: io.BytesIO) -> None:
    """
    Write the Errors / Items / Course Summary sheets.

    Sheet names and column layout match the reference tool exactly.
    Errors are joined with "; " for a readable cell rather than the
    reference's raw Python set repr — the one deliberate formatting
    improvement in this report; every message string itself is
    unchanged.
    """
    import pandas as pd

    errors_rows = result.get("errors", [])
    items_rows = result.get("items", [])
    summary_rows = result.get("summary", [])

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        errors_df = pd.DataFrame([
            {
                "SIS Course ID": r["sis_course_id"],
                "Course Name": r["course_name"],
                "Error(s)": "; ".join(r["errors"]),
            }
            for r in errors_rows
        ])
        if errors_df.empty:
            errors_df = pd.DataFrame(columns=["SIS Course ID", "Course Name", "Error(s)"])
        errors_df.to_excel(writer, sheet_name="Errors", index=False)

        items_df = pd.DataFrame([
            {
                "SIS Course ID": r["sis_course_id"],
                "Item Name": r["item_name"],
                "In Modules": r["in_mod"],
                "Module Published": r["mod_pub"],
                "Item Published": r["item_pub"],
                "Item Exists": r["exists"],
                "Item Type": r["item_type"],
            }
            for r in items_rows
        ])
        if items_df.empty:
            items_df = pd.DataFrame(columns=[
                "SIS Course ID", "Item Name", "In Modules", "Module Published",
                "Item Published", "Item Exists", "Item Type",
            ])
        items_df.to_excel(writer, sheet_name="Items", index=False)

        summary_df = pd.DataFrame([
            {
                "SIS Course ID": r["sis_course_id"],
                "Course Name": r["course_name"],
                "Any Respondus Items Present": r["any_present"],
                "Tab Enabled": r["tab_enabled"],
                "Has Page": r["has_page"],
                "Has File/Guide": r["has_file"],
                "Has Link": r["has_link"],
                "Has Classic Quiz": r["has_classic_quiz"],
                "Has New Quiz": r["has_new_quiz"],
            }
            for r in summary_rows
        ])
        if summary_df.empty:
            summary_df = pd.DataFrame(columns=[
                "SIS Course ID", "Course Name", "Any Respondus Items Present",
                "Tab Enabled", "Has Page", "Has File/Guide", "Has Link",
                "Has Classic Quiz", "Has New Quiz",
            ])
        summary_df.to_excel(writer, sheet_name="Course Summary", index=False)

        for sheet_name, df in (
            ("Errors", errors_df), ("Items", items_df), ("Course Summary", summary_df),
        ):
            worksheet = writer.sheets[sheet_name]
            for i, col in enumerate(df.columns):
                if df.empty:
                    max_len = len(str(col))
                else:
                    max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
                worksheet.set_column(i, i, min(max_len + 2, 50))
