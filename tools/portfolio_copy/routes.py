"""
FastAPI router for portfolio_copy.

Mounted at ``/api/portfolio_copy``. Endpoints, adapted from the
reference's ``api/routes.py`` but the run goes through this monorepo's
JobRegistry/SSE pattern instead of the reference's own in-memory
polling-only run store:

- ``POST ""``                 — start a copy run (job)
- ``GET /{job_id}``          — status snapshot
- ``GET /{job_id}/stream``   — SSE progress
- ``GET /{job_id}/rows``     — completed CopyResult rows as JSON
- ``GET /{job_id}/download`` — xlsx report of the completed run
- ``DELETE /{job_id}``       — cancel
- ``GET /profiles``          — available profiles, so the frontend can
  build a profile selector without hardcoding the list (mirrors the
  reference's ``GET /api/config``'s ``profiles`` list)
- ``GET /config``            — which non-live environments are configured

``env`` (live/beta/test) is a genuine per-request field here, unlike
delete_inactive/publish_courses/portfolio_provisioning's static,
process-wide CANVAS_ENV — see config.py's module docstring.
"""

from __future__ import annotations

import dataclasses
import io
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.portfolio_copy.config import is_env_configured
from tools.portfolio_copy.orchestration import run_portfolio_copy
from tools.portfolio_copy.profiles import PROFILES, get_profile
from tools.portfolio_copy.exceptions import UnknownProfileError
from tools.portfolio_copy.schemas import CopyResultOut, JobCreated, ProfileOut, StartRunIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/portfolio_copy", tags=["portfolio_copy"])


@router.get("/profiles", response_model=list[ProfileOut])
async def list_profiles() -> list[dict]:
    """Every available copy profile, so the frontend can build a profile selector (and reveal the email textarea for search-mode profiles) without hardcoding the list."""
    return [
        {"key": p.key, "label": p.label, "source_mode": p.source_mode,
         "dest_sub_account_id": p.dest_sub_account_id}
        for p in PROFILES.values()
    ]


@router.get("/config")
async def get_config() -> dict:
    """Non-sensitive config the frontend needs at startup: which non-live environments are configured."""
    return {
        "beta_configured": is_env_configured("beta"),
        "test_configured": is_env_configured("test"),
    }


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    body: StartRunIn,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start a portfolio copy run for the given profile. Submits a background job; poll/stream by job_id for progress."""
    try:
        profile = get_profile(body.profile)
    except UnknownProfileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    if body.dest_account_id is not None:
        profile = dataclasses.replace(profile, dest_sub_account_id=body.dest_account_id)

    if profile.source_mode == "search" and not any(e.strip() for e in body.emails or []):
        raise HTTPException(
            status_code=422,
            detail=f"The '{profile.key}' profile requires at least one email address.",
        )

    if not is_env_configured(body.env):
        raise HTTPException(
            status_code=422,
            detail=f"CANVAS_BASE_URL_{body.env.upper()} is not configured — cannot target the {body.env} environment.",
        )

    async def work(job):
        """Background job body: runs the copy pipeline with the validated request."""
        return await run_portfolio_copy(
            job, profile, body.dry_run, body.env, body.emails, canvas=canvas,
        )

    job = registry.submit(tool="portfolio_copy", work=work)
    logger.info(
        "portfolio_copy job %s created: profile=%s dest_account=%d dry_run=%s env=%s emails=%d",
        job.id, profile.key, profile.dest_sub_account_id, body.dry_run, body.env,
        len(body.emails or []),
    )
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """
    Cancel a running job. Stops before the next Canvas call; a content
    migration Canvas has already queued keeps running on Canvas's side.
    """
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
    """Status snapshot for polling; the result's row list is replaced by row_count to keep it small."""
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
    """Server-Sent Events stream of the job's progress, ending with result, error or cancelled."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Encode each job event as one SSE `data:` frame."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _require_succeeded(registry: JobRegistry, job_id: str):
    """Return the job if it finished successfully; otherwise 404 (unknown) or 409 (still running, failed or cancelled)."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return job


@router.get("/{job_id}/rows", response_model=list[CopyResultOut])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the completed run's per-portfolio rows as JSON."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Generate and stream an Excel results report for a completed run."""
    job = _require_succeeded(registry, job_id)
    result = job.result or {}
    rows = result.get("rows", [])
    buffer = _write_xlsx_to_buffer(rows)

    filename = f"portfolio_copy_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_xlsx_to_buffer(rows: list[dict]) -> io.BytesIO:
    """Build the one-sheet "Portfolio Copy" xlsx from result rows, with columns sized to their content."""
    import pandas as pd

    columns = ["email", "username", "source_id", "source_code", "dest_id", "success", "error"]
    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="Portfolio Copy", index=False)
        worksheet = writer.sheets["Portfolio Copy"]
        for i, col in enumerate(df.columns):
            if df.empty:
                max_len = len(str(col))
            else:
                max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 60))
    buffer.seek(0)
    return buffer
