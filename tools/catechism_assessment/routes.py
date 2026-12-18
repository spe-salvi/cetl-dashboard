"""
FastAPI router for the Catechism Assessment review.

Mounted at ``/api/catechism_assessment``. Endpoints:

- ``POST /``                — validate request, submit job to registry
- ``DELETE /{job_id}``      — request cancellation
- ``GET /{job_id}``         — status + stats snapshot (tables collapsed to counts)
- ``GET /{job_id}/stream``  — SSE progress events
- ``GET /{job_id}/rows``    — the term, blueprint rows and section rows as JSON
- ``GET /{job_id}/download``— Excel report (Blueprints / Sections sheets)

The update (see ``update``):

- ``POST /plan``            — Prepare: read the term and work out the changes (no writes)
- ``GET /{job_id}/plan``    — the prepared plan
- ``POST /apply``           — Apply a prepared plan, with the person's blueprint choices
- ``GET /{job_id}/outcome`` — what Apply did, step by step

Only Apply changes Canvas. A plan can be applied once, within an hour of
being prepared.

- ``GET /instances``        — the Canvas instances a run can use (Live, Beta, Test)

Review and Prepare take ``instance`` (default ``"live"``); Apply always
uses the instance its plan was prepared on (see
``elearning_shared.canvas_instances``).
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

from tools.catechism_assessment.checks import CAMPUS_LABELS
from tools.catechism_assessment.orchestration import run_catechism_review
from tools.catechism_assessment.schemas import (
    ApplyRequest,
    JobCreated,
    PlanRequest,
    ReviewRequest,
    RowsResponse,
)
from tools.catechism_assessment.update import resolve_choices, run_catechism_apply, run_catechism_plan

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/catechism_assessment", tags=["catechism_assessment"])

# A plan older than this is stale: sections and blueprints may have changed.
PLAN_MAX_AGE = timedelta(hours=1)


def _finished_job(registry: JobRegistry, job_id: str):
    """The job, or 404 if unknown / 409 if it hasn't succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail=f"Job is not complete (status: {job.status.value})")
    return job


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


@router.post("", response_model=JobCreated, status_code=202)
async def start_review(
    request: ReviewRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Start a review of one term and return its job id; the work runs in the background."""
    request_data = request.model_dump(mode="json")  # dates as ISO strings
    client, info = _run_client(request.instance, canvas)

    async def work(job):
        """Run the review inside the job registry."""
        _announce(job, info)
        return {"instance": info, **await run_catechism_review(job, request_data, canvas=client)}

    job = registry.submit(tool="catechism_assessment", work=work)
    logger.info("Catechism review job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.post("/plan", response_model=JobCreated, status_code=202)
async def start_plan(
    request: PlanRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Prepare an update: read the term and work out every change. Nothing in Canvas changes."""
    request_data = request.model_dump(mode="json")
    client, info = _run_client(request.instance, canvas)

    async def work(job):
        """Run Prepare inside the job registry."""
        _announce(job, info)
        return {"kind": "plan", "instance": info,
                **await run_catechism_plan(job, request_data, canvas=client)}

    job = registry.submit(tool="catechism_assessment", work=work)
    logger.info("Catechism plan job %s created: %s", job.id, request_data)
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
    was already applied, 422 for a blueprint choice that isn't one of a
    section's options or an instance that is no longer configured.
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
        choices = resolve_choices(plan, request.choices)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    client, info = _run_client((plan.get("instance") or {}).get("key", "live"), canvas)

    async def work(job):
        """Run Apply inside the job registry."""
        _announce(job, info)
        return {"kind": "apply", "instance": info,
                **await run_catechism_apply(job, plan, choices, canvas=client)}

    job = registry.submit(tool="catechism_assessment", work=work)
    plan["applied_job_id"] = job.id
    logger.info("Catechism apply job %s created from plan %s on %s: %s",
                job.id, request.plan_job_id, info["key"], choices)
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_review(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """Ask a running review to stop; 404 for an unknown job, 409 if it already finished."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancel():
        raise HTTPException(status_code=409, detail=f"Job cannot be cancelled (status: {job.status.value})")
    return {"job_id": job_id, "message": "Cancellation requested."}


@router.get("/{job_id}")
async def get_job(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """A JSON snapshot of the job, with the two tables collapsed to counts."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict):
        result = dict(result)
        for key in ("blueprints", "sections"):
            if key in result:
                result[f"{key}_count"] = len(result.pop(key))
        snap["result"] = result
    return snap


@router.get("/{job_id}/stream")
async def stream_progress(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """Stream the job's events to the browser as Server-Sent Events."""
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


@router.get("/{job_id}/rows", response_model=RowsResponse)
async def get_rows(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """The reviewed term with its blueprint and section rows."""
    result = _finished_job(registry, job_id).result or {}
    return {
        "term": result.get("term") or {"id": 0, "name": ""},
        "instance": result.get("instance") or {"key": "live", "label": "Live"},
        "dates": result.get("dates"),
        "blueprints": result.get("blueprints", []),
        "sections": result.get("sections", []),
    }


@router.get("/{job_id}/plan")
async def get_plan(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """A prepared plan: the term, dates, courses, blueprints with their changes and sections."""
    result = _finished_job(registry, job_id).result or {}
    if result.get("kind") != "plan":
        raise HTTPException(status_code=409, detail="That job is not a prepared update.")
    return {k: v for k, v in result.items() if k not in ("metrics", "kind")}


@router.get("/{job_id}/outcome")
async def get_outcome(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> dict:
    """What an Apply job did: each blueprint's and section's steps and notes."""
    result = _finished_job(registry, job_id).result or {}
    if result.get("kind") != "apply":
        raise HTTPException(status_code=409, detail="That job is not an applied update.")
    return {k: v for k, v in result.items() if k not in ("metrics", "kind")}


@router.get("/{job_id}/download")
async def download_report(job_id: str, registry: JobRegistry = Depends(get_job_registry)) -> StreamingResponse:
    """Stream the two-sheet Excel report (Blueprints / Sections)."""
    result = _finished_job(registry, job_id).result or {}
    buffer = io.BytesIO()
    _write_xlsx_to_buffer(result, buffer)
    buffer.seek(0)
    key = (result.get("instance") or {}).get("key", "live")
    filename = f"catechism_assessment_{'' if key == 'live' else key + '_'}{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _exam_columns(row: dict, n: int) -> dict:
    """An exam's dates and settings as report columns ("" when the exam wasn't found)."""
    exam = row.get(f"exam{n}") or {}
    return {
        f"Exam {n} Available From": exam.get("unlock_at_local", ""),
        f"Exam {n} Due": exam.get("due_at_local", ""),
        f"Exam {n} Until": exam.get("lock_at_local", ""),
    }


def _exam_settings(row: dict, n: int) -> dict:
    """An exam's settings as report columns, for the Blueprints sheet."""
    exam = row.get(f"exam{n}") or {}
    if not exam:
        return {f"Exam {n} Settings": ""}
    yes_no = lambda v: "Yes" if v else "No"  # noqa: E731
    return {
        f"Exam {n} Settings": (
            f"{exam.get('time_limit')} min, {exam.get('allowed_attempts')} attempt(s), "
            f"{exam.get('question_count')} questions, published: {yes_no(exam.get('published'))}, "
            f"locked: {yes_no(exam.get('locked'))}"
        ),
    }


def _write_xlsx_to_buffer(result: dict, buffer: io.BytesIO) -> None:
    """Write the Blueprints and Sections sheets, issues joined with "; "."""
    import pandas as pd

    blueprint_records = [
        {
            "Blueprint": r.get("name", ""),
            "Code": r.get("course_code", ""),
            "Campus": CAMPUS_LABELS.get(r.get("campus") or "main", ""),
            "Sections This Term": r.get("sections_this_term", 0),
            "Associations From Other Terms": r.get("other_term_associations", 0),
            "Unsynced Changes": r.get("unsynced_changes", 0),
            "Last Sync": r.get("last_sync_local", ""),
            **_exam_columns(r, 1), **_exam_settings(r, 1),
            **_exam_columns(r, 2), **_exam_settings(r, 2),
            "Issues": "; ".join(r.get("issues") or []),
            "URL": r.get("url", ""),
        }
        for r in result.get("blueprints", [])
    ]
    section_records = [
        {
            "Course Code": r.get("course_code", ""),
            "SIS Course ID": r.get("sis_course_id", ""),
            "Name": r.get("name", ""),
            "Campus": CAMPUS_LABELS.get(r.get("campus") or "main", ""),
            "Published": "Yes" if r.get("published") else "No",
            "Blueprint": r.get("blueprint", ""),
            "Module Follows": r.get("module_after", ""),
            **_exam_columns(r, 1), **_exam_columns(r, 2),
            "Issues": "; ".join(r.get("issues") or []),
            "URL": r.get("url", ""),
        }
        for r in result.get("sections", [])
    ]
    blueprint_columns = [
        "Blueprint", "Code", "Campus", "Sections This Term", "Associations From Other Terms",
        "Unsynced Changes", "Last Sync",
        "Exam 1 Available From", "Exam 1 Due", "Exam 1 Until", "Exam 1 Settings",
        "Exam 2 Available From", "Exam 2 Due", "Exam 2 Until", "Exam 2 Settings",
        "Issues", "URL",
    ]
    section_columns = [
        "Course Code", "SIS Course ID", "Name", "Campus", "Published", "Blueprint", "Module Follows",
        "Exam 1 Available From", "Exam 1 Due", "Exam 1 Until",
        "Exam 2 Available From", "Exam 2 Due", "Exam 2 Until", "Issues", "URL",
    ]

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        for sheet, records, columns in (
            ("Blueprints", blueprint_records, blueprint_columns),
            ("Sections", section_records, section_columns),
        ):
            df = pd.DataFrame(records, columns=columns)
            df.to_excel(writer, sheet_name=sheet, index=False)
            worksheet = writer.sheets[sheet]
            for i, col in enumerate(df.columns):
                longest = df[col].astype(str).str.len().max() if not df.empty else 0
                worksheet.set_column(i, i, min(max(len(col), longest or 0) + 2, 60))
