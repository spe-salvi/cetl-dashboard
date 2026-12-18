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
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import Job, JobRegistry, JobStatus

from tools.readygo_feed.config import settings as tool_settings
from tools.readygo_feed.orchestration import run_readygo_feed
from tools.readygo_feed.schemas import JobCreated, ReadyGoRequest, SegmentSummary
from tools.readygo_feed.service import CHANGE_COLUMNS, READYGO_COLUMNS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/readygo_feed", tags=["readygo_feed"])


@router.get("/config")
async def get_config() -> dict:
    """Non-sensitive config the frontend needs at startup: the default term and search term."""
    return {
        "default_term": tool_settings.default_term,
        "default_search_term": tool_settings.search_term,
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
    """
    Reduce a result's segments to label, count and change counts, dropping
    the row data. ``added``/``removed`` are None when the run had no earlier
    run of the same term to compare with.
    """
    summaries = []
    for s in (result or {}).get("segments", []):
        changes = s.get("changes")
        summaries.append({
            "label": s["label"],
            "count": s["count"],
            "added": changes["added"] if changes else None,
            "removed": changes["removed"] if changes else None,
        })
    return summaries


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
    segment = _finished_segment(registry, job_id, label)
    buffer = _write_segment_csv(segment["rows"])
    filename = segment_filename(registry.get(job_id), label)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{job_id}/segments/{label}/changes")
async def download_segment_changes(
    job_id: str,
    label: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """
    Download what changed in one segment since the previous run of the
    same term, as a CSV of added and removed courses. 404 when this run
    had no earlier run of its term to compare with.
    """
    segment = _finished_segment(registry, job_id, label)
    changes = segment.get("changes")
    if changes is None:
        raise HTTPException(
            status_code=404,
            detail="This run has no earlier run of the same term to compare with.",
        )

    buffer = _write_csv(changes["rows"], CHANGE_COLUMNS)
    filename = segment_filename(registry.get(job_id), label, suffix="changes")
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _finished_segment(registry: JobRegistry, job_id: str, label: str) -> dict:
    """One segment of a finished job; 404 for an unknown job or label, 409 while running."""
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
    return segment


def _slug(text: str) -> str:
    """Lower-case `text` and reduce it to letters, digits and single hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def segment_filename(job: Job, label: str, suffix: str = "") -> str:
    """
    Download name for one segment: ``readygo_<term>_<label>_<run date>.csv``,
    e.g. ``readygo_summer-2027_grad_ol_one_2026-12-09.csv``. A `suffix`
    goes after the label: the changes file is
    ``readygo_summer-2027_grad_ol_one_changes_2026-12-09.csv``.

    The term is the run's term name, slugged so it is safe in a header;
    a run without a name falls back to ``term-<id>``. The date is the day
    the run was started, in the server's local time.
    """
    stats = (job.result or {}).get("stats") or {}
    term = _slug(stats.get("term_name") or "")
    if not term:
        term = f"term-{stats['term_id']}" if stats.get("term_id") else "term"
    run_date = job.created_at.astimezone().strftime("%Y-%m-%d")
    name = _slug(label).replace("-", "_") or "segment"
    if suffix:
        name = f"{name}_{suffix}"
    return f"readygo_{term}_{name}_{run_date}.csv"


def _write_segment_csv(rows: list[dict]) -> io.BytesIO:
    """
    Write rows as an in-memory CSV with the ReadyGo column header.

    Matches the reference's utf-8-sig (BOM) encoding, so the CSV opens
    correctly in Excel — ReadyGo's own upload tooling expects this too.
    """
    return _write_csv(rows, READYGO_COLUMNS)


def _write_csv(rows: list[dict], columns: list[str]) -> io.BytesIO:
    """Write rows as an in-memory UTF-8-with-BOM CSV with the given header."""
    text_buffer = io.StringIO()
    writer = csv.DictWriter(text_buffer, fieldnames=columns)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)

    byte_buffer = io.BytesIO(text_buffer.getvalue().encode("utf-8-sig"))
    byte_buffer.seek(0)
    return byte_buffer
