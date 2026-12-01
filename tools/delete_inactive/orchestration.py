"""
Top-level orchestration for delete_inactive.

Adapts the reference's 5-phase ``InactiveEnrollmentService.run()`` into
this monorepo's Job/SSE pattern. Phase structure is unchanged:

  1. Collect the courses in scope for the term.
  2. Fetch every course's inactive enrollments and filter to the
     rollback-safe targetable set.
  3. Build the rollback rows (the SIS-import CSV is generated on demand
     by the download route from these rows, not written to disk here).
  4. Pre-deletion audit log line.
  5. Delete (skipped entirely for a dry run).

Two changes from the reference, both intentional:

  - Environment selection is NOT a per-request field. This tool
    permanently deletes Canvas enrollments, so — like publish_courses,
    the suite's other write tool — it uses the shared, process-wide
    ``CANVAS_ENV`` switch (live/beta/test all now available: this
    tool's build wired ``test`` through, closing a gap where the
    reference's own README documented a 3rd tier its CLI never actually
    accepted). One dashboard process is pinned to one Canvas tier at a
    time, so there's no toggle in the UI that could point a real
    deletion at the wrong environment.
  - Both concurrent phases (enrollment fetch, deletion) are bounded by
    an ``asyncio.Semaphore`` rather than the reference's unbounded
    ``asyncio.gather``, matching every other tool in this migration.

An optional ``cutoff`` field (parsed by ``service.parse_cutoff``) folds
in the sibling delete_inactive_late reference tool's one substantive
addition — restricting the target set to enrollments whose updated_at
precedes a chosen timestamp, for catch-up runs. See models.py's
``is_before_cutoff`` and docs/HISTORY.md for why this became a field
on this tool rather than a separate one.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.delete_inactive.models import (
    EnrollmentOutcome,
    RunSummary,
    TargetedEnrollment,
    filter_targetable,
)
from tools.delete_inactive.service import DeleteInactiveService, parse_cutoff, resolve_term
from tools.delete_inactive.term_config import LAST_REVIEWED, REVIEW_WARN_AFTER_DAYS

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


def _config_staleness_warning() -> str | None:
    """Mirror the reference's yearly-review reminder: warn if term_config.py's LAST_REVIEWED is more than REVIEW_WARN_AFTER_DAYS old."""
    days_since_review = (date.today() - LAST_REVIEWED).days
    if days_since_review > REVIEW_WARN_AFTER_DAYS:
        return (
            f"term_config.py was last reviewed {days_since_review} days ago "
            f"(on {LAST_REVIEWED.isoformat()}). Verify term IDs and definitions "
            f"are current before proceeding."
        )
    return None


async def run_delete_inactive(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
    account_id: int,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> dict:
    """
    Execute one delete_inactive run: resolve the term, fetch its courses,
    fetch + filter their inactive enrollments, and — unless dry_run —
    delete every targeted enrollment.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": {...}}``. ``rows``
        is one entry per targeted enrollment (dict, see
        TargetedEnrollment.to_row) — the source for both the audit xlsx
        and the rollback-CSV download.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    term_key = request_data["term_key"]
    dry_run = request_data.get("dry_run", True)
    cutoff_raw = request_data.get("cutoff")
    cutoff = parse_cutoff(cutoff_raw) if cutoff_raw else None

    term_def = resolve_term(term_key)
    summary = RunSummary(term_key=term_key, term_label=term_def.label, dry_run=dry_run, cutoff=cutoff)
    summary.config_stale_warning = _config_staleness_warning()
    if summary.config_stale_warning:
        job.emit("warning", message=summary.config_stale_warning)

    svc = DeleteInactiveService(canvas, account_id=account_id)

    mode = "DRY RUN" if dry_run else "EXECUTE"
    scope = f", cutoff {cutoff.isoformat()}" if cutoff else ""
    job.emit("start", message=f"[{mode}] Resolving courses for {term_def.label!r}{scope}...")

    # ── Phase 1: collect courses ────────────────────────────────────────
    courses = await svc.get_courses_for_term(term_def)
    summary.courses_scanned = len(courses)
    logger.info("delete_inactive %s: %d course(s) in scope for %r", mode, len(courses), term_def.label)

    if not courses:
        job.emit("warning", message="No courses found for this term — nothing to do.")
        return _finish(summary, [], metrics)

    # ── Phase 2: fetch every course's inactive enrollments, bounded ────
    semaphore = asyncio.Semaphore(concurrency)
    fetched = 0

    async def fetch_bounded(course: dict):
        """Fetch one course's inactive enrollments under the semaphore and emit a scan progress event."""
        nonlocal fetched
        async with semaphore:
            enrollments = await svc.get_inactive_enrollments(course["id"])
        fetched += 1
        job.emit(
            "progress", phase="scan", completed=fetched, total=len(courses),
            pct=round(fetched * 100 / len(courses)),
            desc=f"Scanning courses for inactive enrollments ({fetched}/{len(courses)})",
        )
        return course, enrollments

    scan_results = await asyncio.gather(*[fetch_bounded(c) for c in courses])

    all_targeted: list[TargetedEnrollment] = []
    for course, enrollments in scan_results:
        summary.enrollments_found += len(enrollments)
        targetable, skipped = filter_targetable(course, enrollments, cutoff)
        summary.enrollments_skipped += skipped
        all_targeted.extend(targetable)

    summary.enrollments_targeted = len(all_targeted)
    metrics.record("courses_scanned", summary.courses_scanned)
    metrics.record("enrollments_found", summary.enrollments_found)
    metrics.record("enrollments_targeted", summary.enrollments_targeted)

    logger.info(
        "delete_inactive %s: %d found, %d targeted, %d skipped across %d course(s)",
        mode, summary.enrollments_found, summary.enrollments_targeted,
        summary.enrollments_skipped, summary.courses_scanned,
    )

    if not all_targeted:
        job.emit("warning", message="No targetable inactive enrollments found — nothing to delete.")
        return _finish(summary, [], metrics)

    summary.rollback_available = True
    job.emit(
        "progress", phase="scanned", message=(
            f"{summary.enrollments_targeted} inactive enrollment(s) targeted "
            f"across {summary.courses_scanned} course(s). Rollback CSV ready."
        ),
    )

    # ── Phase 3/4: rollback rows are derived from all_targeted directly by
    # the /rollback download route; log the pre-deletion audit line here. ──
    logger.info(
        "PRE-DELETION AUDIT | term=%s | mode=%s | courses=%d | targeted=%d",
        term_def.label, mode, summary.courses_scanned, summary.enrollments_targeted,
    )

    if dry_run:
        job.emit(
            "progress", message=(
                f"Dry run complete — {summary.enrollments_targeted} enrollment(s) "
                f"would be deleted. Re-run with dry_run=false to apply."
            ),
        )
        return _finish(summary, all_targeted, metrics)

    # ── Phase 5: delete, bounded ─────────────────────────────────────────
    deleted = 0
    total = len(all_targeted)

    async def delete_bounded(te: TargetedEnrollment) -> TargetedEnrollment:
        """Delete one enrollment, recording DELETED or FAILED on it instead of raising, then emit progress."""
        nonlocal deleted
        async with semaphore:
            try:
                await svc.delete_enrollment(te.course_id, te.enrollment_id)
                te.outcome = EnrollmentOutcome.DELETED
            except Exception as exc:  # noqa: BLE001 — one failure must never abort the batch
                logger.error(
                    "Failed to delete enrollment %s (course %s, user %s): %s",
                    te.enrollment_id, te.course_id, te.sis_user_id, exc,
                )
                te.outcome = EnrollmentOutcome.FAILED
                te.detail = str(exc)
        deleted += 1
        job.emit(
            "progress", phase="delete", completed=deleted, total=total,
            pct=round(deleted * 100 / total),
            desc=f"Deleting enrollments ({deleted}/{total})",
        )
        return te

    all_targeted = list(await asyncio.gather(*[delete_bounded(te) for te in all_targeted]))

    summary.deletions_succeeded = sum(1 for te in all_targeted if te.outcome == EnrollmentOutcome.DELETED)
    summary.deletions_failed = sum(1 for te in all_targeted if te.outcome == EnrollmentOutcome.FAILED)

    logger.info(
        "delete_inactive EXECUTE complete: succeeded=%d failed=%d",
        summary.deletions_succeeded, summary.deletions_failed,
    )
    if summary.deletions_failed:
        job.emit(
            "warning",
            message=f"{summary.deletions_failed} deletion(s) failed — see the results "
                     f"for detail. The rollback CSV still covers every targeted "
                     f"enrollment, including ones that failed to delete.",
        )

    return _finish(summary, all_targeted, metrics)


def _finish(summary: RunSummary, targeted: list[TargetedEnrollment], metrics: RunMetrics | None = None) -> dict:
    """Package the summary and targeted enrollments into the job's result dict (rows, stats, metrics)."""
    rows = [te.to_row() for te in targeted]
    stats = {
        "term_key": summary.term_key,
        "term_label": summary.term_label,
        "dry_run": summary.dry_run,
        "cutoff": summary.cutoff.isoformat() if summary.cutoff else None,
        "courses_scanned": summary.courses_scanned,
        "enrollments_found": summary.enrollments_found,
        "enrollments_targeted": summary.enrollments_targeted,
        "enrollments_skipped": summary.enrollments_skipped,
        "deletions_succeeded": summary.deletions_succeeded,
        "deletions_failed": summary.deletions_failed,
        "rollback_available": summary.rollback_available,
        "config_stale_warning": summary.config_stale_warning,
    }
    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot() if metrics else {}}
