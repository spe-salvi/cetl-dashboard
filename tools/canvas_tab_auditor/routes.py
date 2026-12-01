"""
FastAPI router for the Canvas tab auditor.

Mounted at ``/api/canvas_tab_auditor``. Endpoints:

- ``POST /``                — validate request, submit job to registry
- ``DELETE /{job_id}``      — request cancellation
- ``GET /{job_id}``         — status + stats snapshot
- ``GET /{job_id}/stream``  — SSE progress events
- ``GET /{job_id}/rows``    — completed rows as JSON
- ``GET /{job_id}/download``— Excel file download

No ``get_cache`` dependency here — unlike ``accommodations_audit``, this
tool has nothing that benefits from the persistent Canvas-entity cache
(it's a one-shot bulk scan, not repeated point lookups), so it isn't
injected just to match the pattern other tools happen to use.
"""

from __future__ import annotations

import io
import json
import logging
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.canvas_tab_auditor.orchestration import run_tab_audit
from tools.canvas_tab_auditor.schemas import AuditRequest, AuditRowResponse, JobCreated

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/canvas_tab_auditor", tags=["canvas_tab_auditor"])


@router.post("", response_model=JobCreated, status_code=202)
async def start_audit(
    request: AuditRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate and submit a tab-audit job."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Run the audit pipeline for this request inside the job registry."""
        return await run_tab_audit(job, request_data, canvas=canvas)

    job = registry.submit(tool="canvas_tab_auditor", work=work)
    logger.info("Tab audit job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_audit(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running audit to stop; 404 if the job is unknown, 409 if it already finished."""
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
    """Return a JSON snapshot of the job — rows collapsed to a count, stats kept in full."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    if isinstance(snap.get("result"), dict) and "rows" in snap["result"]:
        result = dict(snap["result"])
        result["row_count"] = len(result.pop("rows"))
        snap["result"] = result
    return snap


@router.get("/{job_id}/stream")
async def stream_progress(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Stream the job's start/progress/result events to the browser as Server-Sent Events."""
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


@router.get("/{job_id}/rows", response_model=list[AuditRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return a finished audit's per-course rows as JSON for the results table."""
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
    """Generate and stream a multi-sheet Excel report (Summary/Enabled/Disabled/Errors)."""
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

    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, stats, buffer)
    buffer.seek(0)

    # HTTP headers must be Latin-1 and quotes would end the filename early,
    # so keep only plain ASCII letters, digits, dot, dash, and underscore.
    tool_name_safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(stats.get("tool_name", "audit")))
    filename = f"canvas_tab_audit_{tool_name_safe}_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict], stats: dict, buffer: io.BytesIO) -> None:
    """
    Write a Summary sheet plus Enabled/Disabled/Errors detail sheets.

    Matches the reference tool's report shape — the team's existing
    workflow around these reports (and anyone he's shared them with)
    already expects this exact multi-sheet layout.
    """
    import pandas as pd

    enabled = [r for r in rows if r["status"] == "Yes"]
    disabled = [r for r in rows if r["status"] == "No"]
    errors = [r for r in rows if r["status"] == "Error"]

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        summary_df = pd.DataFrame({
            "Metric": [
                "Tool Name", "Total Courses", "Courses WITH Tool",
                "Courses WITHOUT Tool", "Errors", "Success Rate",
            ],
            "Value": [
                stats.get("tool_name", ""),
                stats.get("total_courses", 0),
                stats.get("courses_enabled", 0),
                stats.get("courses_disabled", 0),
                stats.get("errors", 0),
                f'{stats.get("success_rate", 0)}%',
            ],
        })
        summary_df.to_excel(writer, sheet_name="Summary", index=False)

        for sheet_name, sheet_rows in (
            ("Enabled", enabled), ("Disabled", disabled), ("Errors", errors),
        ):
            if not sheet_rows:
                continue
            df = pd.DataFrame(sheet_rows).rename(columns={
                "course_id": "Course ID", "sis_id": "SIS ID",
                "course_code": "Course Code", "course_name": "Course Name",
                "status": "Tool Status", "error": "Error",
            })
            df.to_excel(writer, sheet_name=sheet_name, index=False)

            worksheet = writer.sheets[sheet_name]
            for i, col in enumerate(df.columns):
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
                worksheet.set_column(i, i, min(max_len + 2, 40))
