"""
Top-level orchestration for the users-without-SIS-ID report.

The router submits ``run_users_without_sis_audit`` to the shared JobRegistry;
it drives the service, emits progress/warning events for the SSE stream, and
returns the result dict the routes read rows and stats from.
"""

from __future__ import annotations

import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.users_without_sis_id.service import DEFAULT_CONCURRENCY, UsersWithoutSisService

logger = logging.getLogger(__name__)

# How many unverified user ids to name in the warning message before truncating.
_WARNING_ID_LIMIT = 20


async def run_users_without_sis_audit(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute the report: list users, flag those without an SIS ID,
    optionally cross-check against the Logins API.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": {...}}``.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    account_id = request_data.get("account_id") or settings.canvas_account_id
    verify_logins = request_data.get("verify_logins", True)
    concurrency = DEFAULT_CONCURRENCY

    svc = UsersWithoutSisService(canvas, account_id=account_id)

    job.emit("start", message=f"Scanning users under account {account_id}...")
    candidates, total_scanned, permission_warning = await svc.list_users_without_sis()

    if permission_warning:
        job.emit(
            "warning",
            message="None of the scanned users have an SIS ID — the token likely "
                    "lacks permission to read SIS IDs. Results below are unreliable.",
        )

    unverified = []
    if verify_logins and candidates:
        total = len(candidates)
        job.emit(
            "progress", completed=0, total=total, pct=0,
            desc=f"Verifying {total} candidate(s) against the Logins API",
        )

        def on_progress(completed: int, total: int) -> None:
            """Turn each finished Logins lookup into a progress event for the SSE stream."""
            job.emit(
                "progress", completed=completed, total=total,
                pct=round(completed / total * 100),
                desc=f"Verified {completed}/{total} candidate(s)",
            )

        candidates, unverified = await svc.verify_via_logins(
            candidates, concurrency, on_progress=on_progress,
        )
        if unverified:
            ids = ", ".join(str(u.id) for u in unverified[:_WARNING_ID_LIMIT])
            more = len(unverified) - _WARNING_ID_LIMIT
            if more > 0:
                ids += f" (+{more} more)"
            job.emit(
                "warning",
                message=f"Could not check logins for {len(unverified)} user(s); they are "
                        f"kept in the report but may have an SIS ID on another login: {ids}",
            )

    candidates.sort(key=lambda u: (u.sortable_name or "").lower())
    rows = [u.to_row() for u in candidates]

    stats = {
        "total_scanned": total_scanned,
        "without_sis_id": len(rows),
        "permission_warning": permission_warning,
        "verify_logins": verify_logins,
        "unverified": len(unverified),
    }
    metrics.record("total_scanned", total_scanned)
    metrics.record("without_sis_id", len(rows))

    logger.info(
        "users_without_sis_id %s complete: %d of %d users without an SIS ID",
        job.id, len(rows), total_scanned,
    )

    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot()}
