"""
FastAPI router for delete_inactive.

Mounted at ``/api/delete_inactive``. Same job/SSE shape as every other
tool, plus a ``GET /terms`` helper (served from the static
TERM_DEFINITIONS config, no Canvas call needed) and two downloads:

  - ``GET /{job_id}/rollback`` — the SIS-import rollback CSV. Available
    the moment a run has targeted enrollments, whether or not it was a
    dry run (a dry-run rollback CSV previews exactly what a real
    deletion would target and can restore).
  - ``GET /{job_id}/download`` — the full xlsx audit report (every
    targeted enrollment, with its outcome).

There is deliberately no ``env`` field anywhere in this router — see
orchestration.py's module docstring for why this write tool uses the
shared, process-wide CANVAS_ENV switch instead of a per-request toggle.
"""

from __future__ import annotations

import csv
import io
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.delete_inactive.exceptions import CutoffParseError, UnknownTermKeyError
from tools.delete_inactive.orchestration import run_delete_inactive
from tools.delete_inactive.schemas import (
    DeleteInactiveRequest,
    EnrollmentRowResponse,
    JobCreated,
    TermOut,
)
from tools.delete_inactive.service import parse_cutoff, resolve_term
from tools.delete_inactive.term_config import TERM_DEFINITIONS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/delete_inactive", tags=["delete_inactive"])


@router.get("/terms", response_model=list[TermOut])
async def list_terms() -> list[dict]:
    """List every configured term key, for a frontend dropdown. Static — no Canvas call."""
    return [
        {"key": key, "label": td.label, "include_orgs": td.include_orgs}
        for key, td in TERM_DEFINITIONS.items()
    ]


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: DeleteInactiveRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Validate the term key and cutoff, then start a dry-run or real-delete job and return its id."""
    request_data = request.model_dump(mode="json")

    # Reject a bad term or cutoff up front (422) rather than starting a
    # job that would only fail once it is running.
    try:
        resolve_term(request.term_key)
        if request.cutoff:
            parse_cutoff(request.cutoff)
    except (UnknownTermKeyError, CutoffParseError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def work(job):
        """Job body: runs the full pipeline against the shared Canvas client."""
        # Any CanvasApiError propagates naturally — the job registry
        # catches it, marks the job FAILED, and records the message.
        return await run_delete_inactive(
            job, request_data, canvas=canvas,
            account_id=settings.canvas_account_id,
            concurrency=request_data.get("concurrency", 20),
        )

    job = registry.submit(tool="delete_inactive", work=work)
    logger.info("delete_inactive job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Ask a running job to stop. Deletions already sent to Canvas are not undone."""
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
    """Return the job's status snapshot, with the row list collapsed to a row_count."""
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
        """Format each job event as one SSE `data:` frame."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{job_id}/rows", response_model=list[EnrollmentRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return every targeted enrollment row of a finished job, for the results table."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/rollback")
async def download_rollback_csv(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """
    SIS-import rollback CSV — one row per targeted enrollment, in the
    exact column order the reference required (user_id, role,
    section_id, status). Available for a dry run too: it previews
    exactly what a real run would target.
    """
    job = _require_succeeded(registry, job_id)
    result = job.result or {}
    rows = result.get("rows", [])
    stats = result.get("stats", {})

    if not rows:
        raise HTTPException(status_code=409, detail="No targeted enrollments — nothing to roll back.")

    buffer = _write_rollback_csv(rows)
    tag = "DRYRUN" if stats.get("dry_run") else "run"
    filename = f"rollback_{stats.get('term_key', 'run')}_{tag}_{job_id[:8]}.csv"
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Full xlsx audit report — every targeted enrollment, with its outcome."""
    job = _require_succeeded(registry, job_id)
    result = job.result or {}
    rows = result.get("rows", [])
    stats = result.get("stats", {})
    dry_run = bool(stats.get("dry_run"))

    buffer = io.BytesIO()
    _write_xlsx_to_buffer(rows, buffer, dry_run=dry_run)
    buffer.seek(0)

    tag = "DRYRUN" if dry_run else "run"
    filename = f"delete_inactive_{stats.get('term_key', 'run')}_{tag}_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _require_succeeded(registry: JobRegistry, job_id: str):
    """Fetch a job that finished successfully, or raise 404 (unknown) / 409 (not done or failed)."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return job


def _write_rollback_csv(rows: list[dict]) -> io.BytesIO:
    """SIS-import format: user_id, role, section_id, status — column order matters, do not reorder without verifying against your institution's SIS spec."""
    text_buffer = io.StringIO()
    writer = csv.DictWriter(
        text_buffer, fieldnames=["user_id", "role", "section_id", "status"], quoting=csv.QUOTE_ALL,
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({
            "user_id": row["sis_user_id"],
            "role": row["role"],
            "section_id": row["sis_section_id"],
            "status": "inactive",
        })

    # utf-8-sig writes a UTF-8 BOM, matching the format Canvas exports and expects on SIS import.
    buffer = io.BytesIO(text_buffer.getvalue().encode("utf-8-sig"))
    return buffer


def _write_xlsx_to_buffer(rows: list[dict], buffer: io.BytesIO, *, dry_run: bool) -> None:
    """Write the audit rows to a one-sheet xlsx, named for whether this was a dry run."""
    import pandas as pd

    columns = [
        "course_id", "sis_course_id", "course_name", "enrollment_id", "user_id",
        "sis_user_id", "sis_section_id", "role", "status", "detail", "timestamp",
    ]
    header_labels = {
        "course_id": "Canvas Course ID", "sis_course_id": "SIS Course ID",
        "course_name": "Course Name", "enrollment_id": "Enrollment ID",
        "user_id": "Canvas User ID", "sis_user_id": "SIS User ID",
        "sis_section_id": "SIS Section ID", "role": "Role", "status": "Status",
        "detail": "Detail", "timestamp": "Timestamp",
    }
    sheet_name = "Dry Run Preview" if dry_run else "Deletion Results"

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
