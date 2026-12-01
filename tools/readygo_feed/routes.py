"""
FastAPI router for readygo_feed.

Mounted at ``/api/readygo_feed``. Unlike every other migrated tool, this
one's natural output is NOT a single xlsx: per the user's explicit choice,
this tool keeps the reference's per-segment CSV download shape
(``GET /api/runs/{run_id}/segments/{label}/download`` in the reference)
rather than converging on the standard single-``/download`` pattern. A
job's result therefore has a ``segments`` list, each with its own ``rows``,
and downloads are served per segment label rather than for the whole job.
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
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.readygo_feed.config import settings as tool_settings
from tools.readygo_feed.orchestration import run_readygo_feed
from tools.readygo_feed.schemas import JobCreated, ReadyGoRequest, SegmentSummary
from tools.readygo_feed.service import READYGO_COLUMNS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/readygo_feed", tags=["readygo_feed"])


@router.get("/config")
async def get_config() -> dict:
    """Non-sensitive config the frontend needs at startup (defaults, whether beta is set up)."""
    beta_configured = True
    try:
        tool_settings.canvas_base_url_beta
        tool_settings.canvas_token_beta
    except Exception:
        beta_configured = False
    return {
        "beta_configured": beta_configured,
        "default_term": tool_settings.default_term,
        "default_search_term": tool_settings.search_term,
        "default_semester_type": tool_settings.semester_type,
    }


@router.post("", response_model=JobCreated, status_code=202)
async def start_run(
    request: ReadyGoRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start a feed-generation job and return its id; the work runs in the background."""
    request_data = request.model_dump(mode="json")

    async def work(job):
        """Job body handed to the registry; runs the orchestration for this request."""
        return await run_readygo_feed(job, request_data, canvas=canvas)

    job = registry.submit(tool="readygo_feed", work=work)
    logger.info("readygo_feed job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Request cancellation of a running job; 409 if it has already finished."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(
            status_code=409,
            detail=f"Job cannot be cancelled (status: {job.status.value})",
        )
    return {"job_id": job_id, "message": "Cancellation requested."}


def _segment_summaries(result: dict | None) -> list[dict]:
    """Reduce a result's segments to label + count, dropping the row data."""
    segments = (result or {}).get("segments", [])
    return [{"label": s["label"], "count": s["count"]} for s in segments]


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Return the job's status snapshot, with segment rows collapsed to counts."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict) and "segments" in result:
        snap["result"] = {
            "stats": result.get("stats"),
            "metrics": result.get("metrics"),
            "segments": _segment_summaries(result),
        }
    return snap


@router.get("/{job_id}/stream")
async def stream_progress(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Stream the job's progress events to the browser as server-sent events."""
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


@router.get("/{job_id}/segments", response_model=list[SegmentSummary])
async def list_segments(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """List a finished job's segments (label and course count)."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return _segment_summaries(job.result)


@router.get("/{job_id}/segments/{label}/download")
async def download_segment(
    job_id: str,
    label: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Download one segment of a finished job as a ReadyGo-format CSV."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )

    segments = (job.result or {}).get("segments", [])
    segment = next((s for s in segments if s["label"] == label), None)
    if segment is None:
        raise HTTPException(status_code=404, detail=f"Segment '{label}' not found on this job")

    buffer = _write_segment_csv(segment["rows"])

    filename = f"readygo_{label}_{job_id[:8]}.csv"
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _write_segment_csv(rows: list[dict]) -> io.BytesIO:
    """
    Write rows as an in-memory CSV with the ReadyGo column header.

    Matches the reference's utf-8-sig (BOM) encoding, so the CSV opens
    correctly in Excel — ReadyGo's own upload tooling expects this too.
    """
    text_buffer = io.StringIO()
    writer = csv.DictWriter(text_buffer, fieldnames=READYGO_COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)

    byte_buffer = io.BytesIO(text_buffer.getvalue().encode("utf-8-sig"))
    byte_buffer.seek(0)
    return byte_buffer
