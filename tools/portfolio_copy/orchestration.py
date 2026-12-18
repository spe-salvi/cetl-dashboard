"""
Top-level orchestration for portfolio_copy's batch run.

Adapts the reference's own polling-only ``api/routes.py``/
``_execute_run`` background task into this monorepo's Job/SSE pattern
(``elearning_shared.jobs.Job``/``JobRegistry``), mirroring
``portfolio_provisioning/orchestration.py``.

Always runs against live Canvas through the DI-injected shared client.
"""

from __future__ import annotations

import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import Job

from tools.portfolio_copy.config import settings as tool_settings
from tools.portfolio_copy.models import RunSummary
from tools.portfolio_copy.profiles import CopyProfile
from tools.portfolio_copy.service import PortfolioCopyService

logger = logging.getLogger(__name__)


def _row_dict(r) -> dict:
    """Flatten one CopyResult into the plain dict stored in the job result and served by /rows."""
    return {
        "source_id": r.source_id,
        "source_code": r.source_code,
        "dest_id": r.dest_id,
        "success": r.success,
        "error": r.error,
        "email": r.email,
        "username": r.username,
        "deleted_ids": list(r.deleted_ids),
    }


async def run_portfolio_copy(
    job: Job,
    profile: CopyProfile,
    dry_run: bool,
    emails: list[str] | None,
    *,
    canvas: CanvasClient,
    overwrite: bool = False,
) -> dict:
    """
    Execute a portfolio-copy run as a background job.

    Returns
    -------
    dict
        ``{"rows": [...], "summary": {...}}``. ``rows`` is one dict per
        CopyResult (see _row_dict) — the shape the frontend's results
        table consumes.
    """
    def emit(event_type: str, **data) -> None:
        """Forward a service progress event onto the job's SSE stream."""
        job.emit(event_type, **data)

    service = PortfolioCopyService(
        canvas=canvas,
        profile=profile,
        emit=emit,
        copy_poll_interval=tool_settings.copy_poll_interval,
        copy_timeout_seconds=tool_settings.copy_timeout_seconds,
    )

    summary: RunSummary = await service.run(dry_run=dry_run, emails=emails, overwrite=overwrite)

    logger.info(
        "portfolio_copy run complete: profile=%s scanned=%d not_found=%d succeeded=%d failed=%d",
        summary.profile, summary.portfolios_scanned,
        summary.portfolios_not_found, summary.copies_succeeded, summary.copies_failed,
    )

    summary_dict = {
        "dry_run": summary.dry_run,
        "profile": summary.profile,
        "portfolios_scanned": summary.portfolios_scanned,
        "portfolios_not_found": summary.portfolios_not_found,
        "copies_succeeded": summary.copies_succeeded,
        "copies_failed": summary.copies_failed,
        "sub_accounts_failed": list(summary.sub_accounts_failed),
        "overwrite": summary.overwrite,
        "old_courses_deleted": summary.old_courses_deleted,
    }

    return {
        "rows": [_row_dict(r) for r in summary.results],
        "summary": summary_dict,
    }
