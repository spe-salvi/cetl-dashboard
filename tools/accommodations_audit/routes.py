"""
FastAPI router for the accommodations audit tool.

Mounted at ``/api/accommodations_audit`` by ``api/main.py``. Endpoints:

- ``GET/POST/DELETE /report``   — the stored approved-accommodations report
- ``POST /``                    — validate scope, submit a CAS comparison audit job
- ``POST /extensions``          — submit a stand-alone extensions & attempts report job
- ``GET /{job_id}/reconciliation`` — comparison of the job against the report
- ``POST /{job_id}/reconcile``  — compare after the fact (stored or uploaded report)
- ``DELETE /{job_id}``          — request cancellation
- ``GET /{job_id}``             — status + metrics snapshot
- ``GET /{job_id}/stream``      — SSE progress events
- ``GET /{job_id}/rows``        — completed rows as JSON
- ``GET /{job_id}/download``    — Excel file download

Jobs live in the shared ``JobRegistry`` (from ``elearning_shared.jobs``),
so the dashboard-wide ``/api/jobs`` administration surface (Phase 4) will
see them alongside every other tool's jobs.
"""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from api.dependencies import get_cache, get_canvas, get_job_registry
from elearning_shared.cache import SqliteCache
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.accommodations_audit import report_store
from tools.accommodations_audit.gold_standard import (
    GoldStandardFormatError,
    load_gold_standard,
)
from tools.accommodations_audit.orchestration import run_audit, run_extensions_report
from tools.accommodations_audit.report_scope import MODE_REPORT, MODE_TERM, build_comparison
from tools.accommodations_audit.schemas import (
    AuditRequest,
    AuditRowResponse,
    ExtensionsRequest,
    GoldStandardLoadStatsResponse,
    JobCreated,
    ReconciliationResponse,
    ReportInfoResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/accommodations_audit",
    tags=["accommodations_audit"],
)


# ---------------------------------------------------------------------------
# POST — submit a job
# ---------------------------------------------------------------------------

def _validate_scope(request) -> None:
    """
    422 unless at least one scope field is given, a quiz comes with a course,
    and a course given by name comes with a term.

    A course name is searched within one term (the same course code exists
    in every semester), so without a term the job would fail only after it
    had started.
    """
    if not any(getattr(request, f) is not None for f in ("term", "course", "quiz", "user")):
        raise HTTPException(status_code=422, detail="Enter at least one scope field.")
    if request.quiz is not None and request.course is None:
        raise HTTPException(status_code=422, detail="Quiz requires a course.")
    if request.course is not None and request.term is None and not _is_id(request.course):
        raise HTTPException(status_code=422, detail="A course name needs a term. Enter the term, or the course's Canvas ID.")


def _is_id(value: str) -> bool:
    """True for a plain Canvas ID (what the job treats as an ID rather than a name)."""
    try:
        int(value)
    except (TypeError, ValueError):
        return False
    return True


@router.post("", response_model=JobCreated, status_code=202)
async def start_audit(
    request: AuditRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
    cache: SqliteCache = Depends(get_cache),
) -> JobCreated:
    """Validate scope, submit a CAS comparison audit job, return the job id."""
    _validate_scope(request)
    if not request.types:
        raise HTTPException(status_code=422, detail="Select at least one accommodation type.")
    has_term   = request.term   is not None
    has_course = request.course is not None
    has_quiz   = request.quiz   is not None
    has_user   = request.user   is not None

    # Report-scoped: a term and nothing narrower, with a report on file and
    # no explicit request for a whole-term sweep. Course/quiz/user searches
    # and sweeps behave exactly as they always have.
    report_scoped = (
        has_term and not (has_course or has_quiz or has_user)
        and not request.sweep_term
        and report_store.get_info() is not None
    )

    request_data = request.model_dump(mode="json")
    request_data["report_scoped"] = report_scoped

    async def work(job):
        """The job body the registry runs in the background: the full audit pipeline."""
        return await run_audit(job, request_data, canvas=canvas, cache=cache)

    job = registry.submit(tool="accommodations_audit", work=work)
    logger.info("Audit job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id)


@router.post("/extensions", response_model=JobCreated, status_code=202)
async def start_extensions_report(
    request: ExtensionsRequest,
    registry: JobRegistry = Depends(get_job_registry),
    canvas: CanvasClient = Depends(get_canvas),
    cache: SqliteCache = Depends(get_cache),
) -> JobCreated:
    """Submit a stand-alone report of quiz date extensions and additional attempts."""
    _validate_scope(request)
    request_data = request.model_dump(mode="json")

    async def work(job):
        """The job body: read overrides and attempts across the scope."""
        return await run_extensions_report(job, request_data, canvas=canvas, cache=cache)

    job = registry.submit(tool="accommodations_audit", work=work)
    logger.info("Extensions report job %s created: %s", job.id, request_data)
    return JobCreated(job_id=job.id, message="Extensions report started")


# ---------------------------------------------------------------------------
# /report — the stored approved-accommodations report
#
# Declared before the /{job_id} routes so "report" is never read as a job id.
# ---------------------------------------------------------------------------

@router.get("/report")
async def get_report() -> dict:
    """The stored report's details, or ``{"report": null}`` if none is stored."""
    info = report_store.get_info()
    return {"report": ReportInfoResponse(**vars(info)) if info else None}


@router.post("/report", response_model=ReportInfoResponse)
async def upload_report(
    file: UploadFile = File(..., description="The official approved-accommodations xlsx export."),
) -> ReportInfoResponse:
    """Validate and store the report, replacing any previous one."""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="Expected an .xlsx file.")
    data = await file.read()
    try:
        info = report_store.save_report(file.filename, data)
    except GoldStandardFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # openpyxl raises assorted errors on bad files
        logger.warning("Rejected report upload: %s", exc)
        raise HTTPException(
            status_code=422,
            detail="Could not read the uploaded file as an Excel workbook.",
        ) from exc
    logger.info("Stored approved-accommodations report %r (%d bytes)", info.filename, info.size_bytes)
    return ReportInfoResponse(**vars(info))


@router.delete("/report")
async def delete_report() -> dict:
    """Remove the stored report; later audits run without a comparison until a new one is uploaded."""
    report_store.delete_report()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# DELETE — cancel a job
# ---------------------------------------------------------------------------

@router.delete("/{job_id}", status_code=200)
async def cancel_audit(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Request cancellation of a running job."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    if not job.cancel():
        raise HTTPException(
            status_code=409,
            detail=f"Job cannot be cancelled (status: {job.status.value})",
        )

    logger.info("Audit job %s cancellation requested.", job_id)
    return {"job_id": job_id, "message": "Cancellation requested."}


# ---------------------------------------------------------------------------
# GET /{job_id} — status snapshot
# ---------------------------------------------------------------------------

@router.get("/{job_id}")
async def get_job(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> dict:
    """Return a JSON snapshot of the job (status, timestamps, metrics if done)."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    snap = job.snapshot()
    # The full row list can be large — return metrics only, and let clients
    # hit /rows explicitly if they want the full result.
    if isinstance(snap.get("result"), dict) and "rows" in snap["result"]:
        result = dict(snap["result"])
        result["row_count"] = len(result.pop("rows"))
        # Findings can run to thousands of entries -- served by
        # GET /{job_id}/reconciliation; the snapshot only notes they exist.
        result["has_reconciliation"] = result.pop("reconciliation", None) is not None
        result.pop("quiz_catalog", None)
        snap["result"] = result
    return snap


# ---------------------------------------------------------------------------
# GET /{job_id}/stream — SSE
# ---------------------------------------------------------------------------

@router.get("/{job_id}/stream")
async def stream_progress(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """
    SSE stream of the job's events until it reaches a terminal state.

    The shared ``Job.stream()`` handles ordering: emitted events first,
    terminal event (result/error/cancelled) last, then the iterator ends.
    We wrap each event in SSE framing.
    """
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_generator():
        """Wrap each job event as an SSE 'data:' frame until the job's stream ends."""
        async for event in job.stream():
            yield f"data: {json.dumps(event.to_dict())}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable proxy buffering
        },
    )


# ---------------------------------------------------------------------------
# GET /{job_id}/rows — JSON rows
# ---------------------------------------------------------------------------

@router.get("/{job_id}/rows", response_model=list[AuditRowResponse])
async def get_rows(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> list[dict]:
    """Return the completed audit rows as JSON."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )

    result = job.result or {}
    return result.get("rows", [])


# ---------------------------------------------------------------------------
# POST /{job_id}/reconcile — compare against the official approved report
# ---------------------------------------------------------------------------

def _comparison_response(comparison: dict, stats, report_filename: str | None) -> ReconciliationResponse:
    """Package a build_comparison result plus the report's parse stats into the API response model."""
    return ReconciliationResponse(
        findings=comparison["findings"],
        summary=comparison["summary"],
        gold_standard_load=GoldStandardLoadStatsResponse(
            total_rows=stats.total_rows,
            approved_rows=stats.approved_rows,
            canvas_relevant_rows=stats.canvas_relevant_rows,
            unparseable_course_rows=stats.unparseable_course_rows,
        ),
        scope=comparison.get("scope"),
        report_filename=report_filename,
    )


def _completed_job(job_id: str, registry: JobRegistry):
    """Look up a job for the comparison endpoints: 404 if unknown, 409 if it hasn't succeeded."""
    job = registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.SUCCEEDED:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not complete (status: {job.status.value})",
        )
    return job


@router.get("/{job_id}/reconciliation", response_model=ReconciliationResponse)
async def get_reconciliation(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> ReconciliationResponse:
    """The comparison against the stored report that ran with this audit."""
    job = _completed_job(job_id, registry)
    comparison = (job.result or {}).get("reconciliation")
    info = report_store.get_info()
    if comparison is None or info is None:
        raise HTTPException(
            status_code=404,
            detail="This audit was not compared against a stored report.",
        )
    return _comparison_response(comparison, info, info.filename)


@router.post("/{job_id}/reconcile", response_model=ReconciliationResponse)
async def reconcile_audit(
    job_id: str,
    gold_standard_file: UploadFile | None = File(
        None,
        description=(
            "An approved-accommodations xlsx to compare against. Omit to use "
            "the stored report."
        ),
    ),
    registry: JobRegistry = Depends(get_job_registry),
) -> ReconciliationResponse:
    """
    Compare a completed audit against a report after the fact.

    The normal path is automatic: a stored report is compared as part of
    the audit itself (see ``GET /{job_id}/reconciliation``). This endpoint
    covers audits that ran before a report was stored, and one-off
    comparisons against a different file. Pure in-memory join -- no Canvas
    calls.
    """
    job = _completed_job(job_id, registry)
    if (job.result or {}).get("report_kind") == "extensions":
        raise HTTPException(
            status_code=409,
            detail="The extensions report has no Center for Student Success report to compare against.",
        )

    if gold_standard_file is not None and gold_standard_file.filename:
        if not gold_standard_file.filename.endswith(".xlsx"):
            raise HTTPException(status_code=422, detail="Expected an .xlsx file.")

        # openpyxl reads from a path; write the upload out so a clear error
        # (bad zip, corrupt file) doesn't leak framework internals.
        contents = await gold_standard_file.read()
        # Close before parsing: Windows can't reopen a still-open temp file.
        fd, tmp_name = tempfile.mkstemp(suffix=".xlsx")
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(contents)
            try:
                load_result = load_gold_standard(Path(tmp_name))
            except GoldStandardFormatError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except Exception as exc:  # openpyxl raises assorted errors on bad files
                logger.warning("Failed to parse gold standard upload: %s", exc)
                raise HTTPException(
                    status_code=422,
                    detail="Could not read the uploaded file as an Excel workbook.",
                ) from exc
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        report_filename = gold_standard_file.filename
    else:
        load_result = report_store.load_stored()
        if load_result is None:
            raise HTTPException(
                status_code=422,
                detail="No report was uploaded, and none is stored.",
            )
        info = report_store.get_info()
        report_filename = info.filename if info else None

    result = job.result or {}
    # After the fact there is no per-report planning to lean on, so a
    # report-scoped audit compares like a term sweep: only report rows for
    # courses the audit actually covered.
    mode = result.get("scope_mode") or MODE_TERM
    if mode == MODE_REPORT:
        mode = MODE_TERM

    checked = set(result.get("types") or [])
    records = [
        r for r in load_result.records
        if not checked or r.accommodation_type.value in checked
    ]
    comparison = build_comparison(
        records=records,
        rows=result.get("rows", []),
        mode=mode,
        course_given=bool(result.get("course_given")),
        quiz_catalog=result.get("quiz_catalog"),
        searched_student_ids=result.get("searched_student_ids") or (),
    )

    logger.info(
        "Reconciliation for job %s: %d findings (%s)",
        job_id, len(comparison["findings"]), comparison["summary"],
    )
    return _comparison_response(comparison, load_result, report_filename)


# ---------------------------------------------------------------------------
# GET /{job_id}/download — Excel file
# ---------------------------------------------------------------------------

@router.get("/{job_id}/download")
async def download_report(
    job_id: str,
    registry: JobRegistry = Depends(get_job_registry),
) -> StreamingResponse:
    """Generate and stream an Excel report for a completed job."""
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
    buffer = io.BytesIO()
    if result.get("report_kind") == "extensions":
        _write_extensions_xlsx(rows, buffer)
        filename = f"quiz_extensions_attempts_{job_id[:8]}.xlsx"
    else:
        comparison = result.get("reconciliation")
        _write_xlsx_to_buffer(
            rows, buffer, findings=(comparison or {}).get("findings"),
        )
        filename = f"accommodations_audit_{job_id[:8]}.xlsx"
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_EXTENSION_KIND_LABELS = {
    "date_extension": "Date extension",
    "extra_attempt": "Additional attempts",
}


def extensions_sheet_rows(rows: list[dict]) -> list[dict]:
    """Flatten extensions-report rows into the readable columns of the Excel sheet."""
    out = []
    for r in rows:
        d = r.get("details") or {}
        is_ext = r.get("accommodation_type") == "date_extension"
        out.append({
            "Student": r.get("user_name"),
            "SIS ID": r.get("sis_user_id"),
            "Term": r.get("term_name"),
            "Course": r.get("course_name"),
            "Course code": r.get("course_code"),
            "Quiz": r.get("quiz_title"),
            "Engine": r.get("engine"),
            "Granted": _EXTENSION_KIND_LABELS.get(r.get("accommodation_type"), r.get("accommodation_type")),
            "Extra attempts": None if is_ext else d.get("extra_attempts"),
            "Student due": d.get("due_at") if is_ext else None,
            "Student available from": d.get("unlock_at") if is_ext else None,
            "Student available until": d.get("lock_at") if is_ext else None,
            "Usual dates from": (
                ("Their section" if d.get("compared_with") == "section" else "Everyone")
                if is_ext else None
            ),
            "Usual due": r.get("quiz_due_at"),
            "Usual available until": r.get("quiz_lock_at"),
            "Canvas course ID": r.get("course_id"),
            "Canvas quiz ID": r.get("quiz_id"),
        })
    return out


def _write_extensions_xlsx(rows: list[dict], buffer: io.BytesIO) -> None:
    """Write the extensions & attempts report as one readable sheet."""
    import pandas as pd

    df = pd.DataFrame(extensions_sheet_rows(rows))
    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Extensions & attempts")
        worksheet = writer.sheets["Extensions & attempts"]
        for i, col in enumerate(df.columns):
            longest = df[col].astype(str).str.len().max() if len(df) else 0
            worksheet.set_column(i, i, min(max(len(str(col)), longest or 0) + 2, 40))


def _write_findings_sheet(writer, findings: list[dict] | None) -> None:
    """Add the report-comparison findings as a second sheet, if there are any."""
    import pandas as pd

    if not findings:
        return
    pd.DataFrame(findings).to_excel(writer, index=False, sheet_name="Report comparison")


def _write_xlsx_to_buffer(
    rows: list[dict], buffer: io.BytesIO, findings: list[dict] | None = None,
) -> None:
    """
    Write audit rows to an Excel workbook, applying conditional formatting.

    Ported verbatim from the reference project's api/routes/audit.py.
    Kept local because it's specific to this tool's row shape and formatting;
    when a second tool needs a similar helper, promote to a shared reporting
    module.
    """
    import pandas as pd

    if not rows:
        df = pd.DataFrame()
        with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
            df.to_excel(writer, index=False, sheet_name="Audit")
            _write_findings_sheet(writer, findings)
        return

    df = pd.DataFrame(rows)

    if "details" in df.columns:
        details_df = pd.json_normalize(df["details"])
        df = df.drop(columns=["details"]).join(details_df)

    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Audit")

        workbook  = writer.book
        worksheet = writer.sheets["Audit"]

        green  = workbook.add_format({"bg_color": "#C6EFCE", "font_color": "#276221"})
        yellow = workbook.add_format({"bg_color": "#FFEB9C", "font_color": "#9C6500"})

        if "has_accommodation" in df.columns:
            col_idx = df.columns.get_loc("has_accommodation")
            worksheet.conditional_format(
                1, col_idx, len(df), col_idx,
                {"type": "cell", "criteria": "==", "value": True,  "format": green},
            )
            worksheet.conditional_format(
                1, col_idx, len(df), col_idx,
                {"type": "cell", "criteria": "==", "value": False, "format": yellow},
            )

        _write_findings_sheet(writer, findings)

        for i, col in enumerate(df.columns):
            max_len = max(len(str(col)), df[col].astype(str).str.len().max() or 0)
            worksheet.set_column(i, i, min(max_len + 2, 40))
