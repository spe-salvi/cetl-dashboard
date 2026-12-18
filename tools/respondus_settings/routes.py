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

The update (see ``update``):

- ``POST /plan``            — Prepare: read the courses and work out the changes (no writes)
- ``GET /{job_id}/plan``    — the prepared plan
- ``POST /apply``           — Apply a prepared plan, minus any courses left out
- ``GET /{job_id}/outcome`` — what Apply did, step by step

Only Apply changes Canvas. A plan can be applied once, within an hour of
being prepared.

- ``GET /instances``        — the Canvas instances a run can use (Live, Beta, Test)

An audit and Prepare take ``instance`` (default ``"live"``); Apply always
uses the instance its plan was prepared on (see
``elearning_shared.canvas_instances``). Each result carries ``instance``.
"""

from __future__ import annotations

import io
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared import canvas_instances as instances
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.respondus_settings.orchestration import run_respondus_audit
from tools.respondus_settings.schemas import (
    ApplyRequest,
    AuditRequest,
    JobCreated,
    PlanRequest,
    SummaryRowResponse,
)
from tools.respondus_settings.update import resolve_courses, run_respondus_apply, run_respondus_plan

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/respondus_settings", tags=["respondus_settings"])

# A plan older than this is stale: courses may have changed. (Apply re-reads
# each course anyway; this keeps what the person looked over close to it.)
PLAN_MAX_AGE = timedelta(hours=1)


def _finished_job(registry: JobRegistry, job_id: str):
    """The job, or 404 if unknown / 409 if it hasn't succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return job


def _audit_result(registry: JobRegistry, job_id: str) -> dict:
    """A finished audit's result; 409 for a Prepare or Apply job."""
    result = _finished_job(registry, job_id).result or {}
    if result.get("kind"):
        raise HTTPException(status_code=409, detail="That job is not an audit.")
    return result


def _run_client(key: str, canvas: CanvasClient) -> tuple[CanvasClient, dict]:
    """The client and ``{"key", "label", "host"}`` for a run on ``key``; 422 if it can't be used."""
    try:
        client = instances.client_for(key, canvas)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    info = instances.describe(key, canvas)
    info.pop("configured")
    return client, info


def _announce(job, info: dict) -> None:
    """Say on the progress stream when a run isn't on live Canvas."""
    if info["key"] != "live":
        job.emit("progress", message=f"Running against Canvas {info['label']}: {info['host']}")


@router.get("/instances")
async def list_instances(canvas: CanvasClient = Depends(get_canvas)) -> list[dict]:
    """
    The Canvas instances a run can use, each with its host (no tokens) and
    whether it is configured. Declared before ``/{job_id}`` so that path
    doesn't swallow it.
    """
    return [instances.describe(key, canvas) for key in instances.INSTANCES]


@router.post("/plan", response_model=JobCreated, status_code=202)
async def start_plan(
    request: PlanRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Prepare an update: read the courses and work out every change. Nothing in Canvas changes."""
    request_data = request.model_dump(mode="json")
    client, info = _run_client(request.instance, canvas)

    async def work(job):
        """Run Prepare inside the job registry."""
        _announce(job, info)
        return {"kind": "plan", "instance": info,
                **await run_respondus_plan(job, request_data, canvas=client)}

    job = registry.submit(tool="respondus_settings", work=work)
    logger.info("Respondus plan job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.post("/apply", response_model=JobCreated, status_code=202)
async def start_apply(
    request: ApplyRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """
    Apply a prepared plan, on the Canvas it was prepared on. 404 for an
    unknown plan, 409 if it isn't a finished plan, is over an hour old or
    was already applied, 422 for a left-out course that isn't in the plan,
    nothing left to change, or an instance that is no longer configured.
    """
    plan_job = _finished_job(registry, request.plan_job_id)
    plan = plan_job.result or {}
    if plan.get("kind") != "plan":
        raise HTTPException(status_code=409, detail="That job is not a prepared update.")
    if plan.get("applied_job_id"):
        raise HTTPException(status_code=409, detail="This plan was already applied. Prepare the update again.")
    finished = plan_job.finished_at or datetime.now(timezone.utc)
    if datetime.now(timezone.utc) - finished > PLAN_MAX_AGE:
        raise HTTPException(status_code=409, detail="This plan is over an hour old. Prepare the update again.")
    try:
        course_ids = resolve_courses(plan, request.skip)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not course_ids:
        raise HTTPException(status_code=422, detail="No course left to change.")
    client, info = _run_client((plan.get("instance") or {}).get("key", "live"), canvas)

    async def work(job):
        """Run Apply inside the job registry."""
        _announce(job, info)
        return {"kind": "apply", "instance": info,
                **await run_respondus_apply(job, plan, course_ids, canvas=client)}

    job = registry.submit(tool="respondus_settings", work=work)
    plan["applied_job_id"] = job.id
    logger.info("Respondus apply job %s created from plan %s on %s: %d course(s), skipping %s",
                job.id, request.plan_job_id, info["key"], len(course_ids), request.skip)
    return JobCreated(job_id=job.id)


@router.get("/{job_id}/plan")
async def get_plan(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """A prepared plan: the source course and each course with its changes."""
    result = _finished_job(registry, job_id).result or {}
    if result.get("kind") != "plan":
        raise HTTPException(status_code=409, detail="That job is not a prepared update.")
    return {k: v for k, v in result.items() if k not in ("metrics", "kind", "applied_job_id")}


@router.get("/{job_id}/outcome")
async def get_outcome(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """What an Apply job did: each course's steps and notes."""
    result = _finished_job(registry, job_id).result or {}
    if result.get("kind") != "apply":
        raise HTTPException(status_code=409, detail="That job is not an applied update.")
    return {k: v for k, v in result.items() if k not in ("metrics", "kind")}


@router.post("", response_model=JobCreated, status_code=202)
async def start_audit(
    request: AuditRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start an audit job for the requested terms and return its id; the work runs in the background."""
    request_data = request.model_dump(mode="json")
    client, info = _run_client(request.instance, canvas)

    async def work(job):
        """Run the audit pipeline inside the job registry."""
        _announce(job, info)
        return {"instance": info, **await run_respondus_audit(job, request_data, canvas=client)}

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
        for key in ("errors", "items", "summary", "courses"):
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
    return _audit_result(registry, job_id).get("summary", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Generate and stream the three-sheet Excel report (Errors/Items/Course Summary)."""
    result = _audit_result(registry, job_id)
    buffer = io.BytesIO()
    _write_xlsx_to_buffer(result, buffer)
    buffer.seek(0)

    key = (result.get("instance") or {}).get("key", "live")
    filename = f"respondus_settings_{'' if key == 'live' else key + '_'}{job_id[:8]}.xlsx"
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
