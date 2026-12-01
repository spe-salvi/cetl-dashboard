"""
Top-level orchestration for portfolio_provisioning's batch flow.

Adapts the reference's ``api/jobs.py``/``run_batch_job`` into this
monorepo's Job/SSE pattern (``elearning_shared.jobs.Job`` /
``JobRegistry``). Batch mode's disambiguation callbacks always defer
(return None) — every ambiguous row lands in the result as
needs_review with its candidates, never blocking the run — mirroring
the reference's own batch behavior exactly.

The single-hire flow (routes.py's ``POST /single``) calls
``ProvisioningService.provision_one`` directly and does not go through
this module — it's synchronous and fast enough not to need a job.
"""

from __future__ import annotations

import logging
from typing import Any

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import Job

from tools.portfolio_provisioning.config import (
    MATCH_CONFIDENCE_THRESHOLD,
    PORTFOLIO_ROOT_ACCOUNT_ID,
    ROOT_ACCOUNT_ID,
)
from tools.portfolio_provisioning.models import ProvisionRequest, ProvisionResult
from tools.portfolio_provisioning.service import ProvisioningService

logger = logging.getLogger(__name__)


async def _defer(*_args: Any) -> None:
    """Disambiguation callback for batch mode: always defer, routing every ambiguous row to needs_review rather than blocking the run — see service.py's module docstring."""
    return None


def _row_dict(r: ProvisionResult) -> dict:
    """Flatten one ProvisionResult into the JSON row served by /rows and shown in the frontend table."""
    status = "needs_review" if r.needs_review else ("success" if r.success else "failed")
    # provision_one() only ever leaves result.user unset before hitting
    # an ambiguity, so whichever is still None tells us which field the
    # candidates belong to.
    ambiguous_field = None
    if r.needs_review:
        ambiguous_field = "professor" if r.user is None else "department"
    return {
        "professor_query": r.request.professor_query,
        "department_query": r.request.department_query,
        "status": status,
        "resolved_user": r.user.name if r.user else None,
        "resolved_department": r.sub_account.name if r.sub_account else None,
        "course_code": r.course_code,
        "course_id": r.course_id,
        "error": r.error,
        "candidates": r.candidates or [],
        "candidate_ids": r.candidate_ids or [],
        "ambiguous_field": ambiguous_field,
    }


async def run_portfolio_provisioning_batch(
    job: Job,
    requests: list[ProvisionRequest],
    dry_run: bool,
    skipped: list[str],
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Run every request from an uploaded sheet through the service, one at
    a time, emitting a progress event per row. Returns ``rows`` (for the
    results table), ``skipped`` (blank sheet rows), ``stats`` (the counts
    shown in the summary) and ``report_rows`` (for the xlsx download).
    """
    service = ProvisioningService(
        canvas=canvas,
        portfolio_root_account_id=PORTFOLIO_ROOT_ACCOUNT_ID,
        user_search_root_account_id=ROOT_ACCOUNT_ID,
        confidence_threshold=MATCH_CONFIDENCE_THRESHOLD,
        choose_department=_defer,
        choose_professor=_defer,
    )

    job.emit("start", total=len(requests), skipped=len(skipped))
    if skipped:
        job.emit("warning", message=f"{len(skipped)} row(s) skipped (blank Professor/Department) — see the skipped list.")

    async def on_progress(i: int, total: int, result: ProvisionResult) -> None:
        """Emit one SSE progress event after each row finishes."""
        pct = int(i / total * 100) if total else 100
        job.emit(
            "progress", completed=i, total=total, pct=pct,
            desc=f"{result.request.professor_query} -> {result.request.department_query}",
        )

    results = await service.run_batch(requests, dry_run=dry_run, on_progress=on_progress)

    succeeded = sum(1 for r in results if r.success and not r.needs_review)
    needs_review = sum(1 for r in results if r.needs_review)
    failed = sum(1 for r in results if not r.success and not r.needs_review)

    logger.info(
        "portfolio_provisioning batch complete: succeeded=%d needs_review=%d failed=%d skipped=%d",
        succeeded, needs_review, failed, len(skipped),
    )

    stats = {
        "dry_run": dry_run,
        "total": len(requests),
        "succeeded": succeeded,
        "needs_review": needs_review,
        "failed": failed,
        "skipped": len(skipped),
    }

    return {
        "rows": [_row_dict(r) for r in results],
        "skipped": skipped,
        "stats": stats,
        # Kept as plain-dict "report rows" rather than the raw
        # ProvisionResult objects (which aren't JSON-serializable and
        # so can't live on job.result) — routes.py's download route
        # rebuilds a report-shaped workbook straight from these dicts
        # via excel_io's _report_rows_to_workbook helper.
        "report_rows": [
            {
                "professor_query": r.request.professor_query,
                "department_query": r.request.department_query,
                "status": ("needs review" if r.needs_review else ("success" if r.success else "failed")),
                "resolved_user": r.user.name if r.user else "",
                "resolved_department": r.sub_account.name if r.sub_account else "",
                "course_code": r.course_code or "",
                "course_id": r.course_id or "",
                "detail": (
                    (r.error or "") + (f"\nCandidates: {'; '.join(r.candidates)}" if r.candidates else "")
                ).strip(),
            }
            for r in results
        ],
    }
