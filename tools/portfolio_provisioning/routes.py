"""
FastAPI router for portfolio_provisioning.

Mounted at ``/api/portfolio_provisioning``. Endpoints, adapted from
the reference's ``api/routes/provision.py`` but batch runs go through
this monorepo's JobRegistry/SSE pattern instead of the reference's own
in-memory job store:

- ``POST /single``           — synchronous single-hire resolve/(create)
- ``POST ""``                 — upload Excel + options, submit a batch job
- ``GET /{job_id}``          — status snapshot
- ``GET /{job_id}/stream``   — SSE progress
- ``GET /{job_id}/rows``     — completed rows as JSON
- ``GET /{job_id}/skipped``  — blank-row skip descriptions
- ``GET /{job_id}/download`` — color-coded xlsx report
- ``DELETE /{job_id}``       — cancel

There is deliberately no ``env`` field anywhere in this router, same
convention as delete_inactive/publish_courses — the Canvas environment
is fixed for the whole dashboard process via CANVAS_ENV.
"""

from __future__ import annotations

import io
import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas, get_job_registry
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.portfolio_provisioning.config import (
    MATCH_CONFIDENCE_THRESHOLD,
    PORTFOLIO_ROOT_ACCOUNT_ID,
    ROOT_ACCOUNT_ID,
)
from tools.portfolio_provisioning.excel_io import read_requests, write_report_from_rows_to_buffer
from tools.portfolio_provisioning.models import ProvisionRequest
from tools.portfolio_provisioning.orchestration import run_portfolio_provisioning_batch
from tools.portfolio_provisioning.schemas import (
    BatchRowOut,
    CandidateOut,
    JobCreated,
    SingleProvisionRequest,
    SingleProvisionResponse,
)
from tools.portfolio_provisioning.service import ProvisioningService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/portfolio_provisioning", tags=["portfolio_provisioning"])

_COLUMN_MODES = {"search", "id"}


async def _never_choose(*_args: object) -> None:
    """Disambiguation callback for the single-hire route: always defer, so ambiguity is reported back to the frontend as candidates rather than resolved server-side."""
    return None


@router.post("/single", response_model=SingleProvisionResponse)
async def provision_single(
    body: SingleProvisionRequest,
    canvas: CanvasClient = Depends(get_canvas),
) -> SingleProvisionResponse:
    """
    Resolve (and, unless dry_run, create) one portfolio course.

    If either the professor or department is ambiguous, responds with
    status="ambiguous_professor"/"ambiguous_department" and a
    candidate list — not an HTTP error — so the frontend can show a
    picker and re-POST with user_id_override/sub_account_id_override
    set from the chosen candidate's id.
    """
    service = ProvisioningService(
        canvas=canvas,
        portfolio_root_account_id=PORTFOLIO_ROOT_ACCOUNT_ID,
        user_search_root_account_id=ROOT_ACCOUNT_ID,
        confidence_threshold=MATCH_CONFIDENCE_THRESHOLD,
        choose_department=_never_choose,
        choose_professor=_never_choose,
    )
    request = ProvisionRequest(
        professor_query=body.professor,
        department_query=body.department,
        user_id_override=body.user_id_override,
        sub_account_id_override=body.sub_account_id_override,
    )

    try:
        result = await service.provision_one(request, dry_run=body.dry_run)
    except Exception as exc:  # unexpected — surface rather than swallow
        logger.exception("Single provision failed unexpectedly")
        raise HTTPException(status_code=500, detail=str(exc))

    if result.needs_review:
        which = "ambiguous_professor" if result.user is None else "ambiguous_department"
        candidates = [
            CandidateOut(label=label, id=cid)
            for label, cid in zip(result.candidates or [], result.candidate_ids or [])
        ]
        return SingleProvisionResponse(
            status=which,
            professor_query=body.professor,
            department_query=body.department,
            error=result.error,
            candidates=candidates,
        )

    return SingleProvisionResponse(
        status="success" if result.success else "failed",
        professor_query=body.professor,
        department_query=body.department,
        resolved_user=result.user.name if result.user else None,
        resolved_department=result.sub_account.name if result.sub_account else None,
        course_code=result.course_code,
        course_id=result.course_id,
        error=result.error,
    )


@router.post("", response_model=JobCreated, status_code=202)
async def upload_batch(
    file: UploadFile = File(...),
    dry_run: bool = Form(True),
    professor_mode: str = Form("search"),
    department_mode: str = Form("search"),
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
) -> JobCreated:
    """Upload a Professor/Department Excel sheet and start a batch job. professor_mode/department_mode: "search" (default) or "id" — see excel_io.read_requests()."""
    for label, mode in (("professor_mode", professor_mode), ("department_mode", department_mode)):
        if mode not in _COLUMN_MODES:
            raise HTTPException(
                status_code=422, detail=f"{label} must be 'search' or 'id', not '{mode}'.",
            )
    contents = await file.read()
    try:
        requests, skipped = read_requests(
            io.BytesIO(contents), professor_mode=professor_mode, department_mode=department_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    async def work(job):
        """Job body handed to the registry: runs the whole batch against Canvas."""
        return await run_portfolio_provisioning_batch(
            job, requests, dry_run, skipped, canvas=canvas,
        )

    job = registry.submit(tool="portfolio_provisioning", work=work)
    logger.info(
        "portfolio_provisioning batch job %s created: %d row(s), %d skipped, dry_run=%s, "
        "professor_mode=%s, department_mode=%s",
        job.id, len(requests), len(skipped), dry_run, professor_mode, department_mode,
    )
    return JobCreated(job_id=job.id)


@router.delete("/{job_id}", status_code=200)
async def cancel_run(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Cancel a running batch. Rows already written to Canvas stay written; no further rows are started."""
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
    """Return the job's status snapshot, with the row lists collapsed to a row_count to keep it small."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    result = snap.get("result")
    if isinstance(result, dict) and "rows" in result:
        result = dict(result)
        result["row_count"] = len(result.pop("rows"))
        result.pop("report_rows", None)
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
        """Encode each job event as one SSE `data:` line."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _require_succeeded(registry: JobRegistry, job_id: str):
    """Look up a job for the result endpoints: 404 if unknown, 409 if it hasn't finished successfully."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return job


@router.get("/{job_id}/rows", response_model=list[BatchRowOut])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the completed batch's rows as JSON."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("rows", [])


@router.get("/{job_id}/skipped", response_model=list[str])
async def get_skipped(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[str]:
    """Rows the upload itself left out — blank Professor and/or Department — as one-line descriptions."""
    job = _require_succeeded(registry, job_id)
    return (job.result or {}).get("skipped", [])


@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Generate and stream the color-coded Excel results report for a completed batch job."""
    job = _require_succeeded(registry, job_id)
    report_rows = (job.result or {}).get("report_rows", [])
    buffer = write_report_from_rows_to_buffer(report_rows)

    filename = f"portfolio_provisioning_{job_id[:8]}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
