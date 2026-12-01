"""The step-by-step pipeline for one publish_courses run.

The router starts `run_publish_courses` as a background job; it finds the term, lists its courses,
filters them, and applies the action, sending progress events the page shows live.
"""

from __future__ import annotations

import asyncio
import logging
import re

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.publish_courses.models import Action, Modality, RunSummary
from tools.publish_courses.service import (
    DEFAULT_ONLINE_SIS_PATTERN,
    PublishCoursesService,
    apply_action_to_course,
    classify_modality,
    course_matches_filter,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


async def run_publish_courses(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one publish/unpublish batch: resolve the term, fetch its
    courses, filter by modality, and apply the action to each course in
    scope — concurrently, bounded by ``concurrency``.

    A dry run goes through this exact same path; the only difference is
    that ``apply_action_to_course`` returns DRY_RUN outcomes instead of
    making the Canvas write call. The result shape (and therefore the
    xlsx download) is identical either way, so a dry-run preview is
    downloadable exactly like a real run's results.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": {...}}``.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    account_id = request_data.get("account_id") or settings.canvas_account_id
    term_id = request_data.get("term_id")
    term_name = request_data.get("term_name")
    action = Action(request_data["action"])
    modality = Modality(request_data.get("modality", Modality.ALL.value))
    dry_run = request_data.get("dry_run", False)
    concurrency = request_data.get("concurrency", DEFAULT_CONCURRENCY)
    online_sis_pattern = request_data.get("online_sis_pattern") or DEFAULT_ONLINE_SIS_PATTERN

    svc = PublishCoursesService(canvas, account_id=account_id)
    online_pattern = re.compile(online_sis_pattern)

    job.emit("start", message="Resolving enrollment term...")
    resolved_id, resolved_name = await svc.resolve_term(term_id=term_id, term_name=term_name)
    logger.info("Resolved term: id=%s name=%r", resolved_id, resolved_name)

    job.emit("progress", message=f"Fetching courses for term {resolved_name!r}...")
    courses = await svc.get_courses_for_term(resolved_id)
    logger.info("Fetched %d course(s) for term %s", len(courses), resolved_id)

    filtered = [
        c for c in courses
        if course_matches_filter(classify_modality(c.get("sis_course_id"), online_pattern), modality)
    ]
    logger.info("%d course(s) match modality filter '%s'", len(filtered), modality.value)

    summary = RunSummary(
        term_id=resolved_id, term_name=resolved_name, action=action,
        modality_filter=modality, dry_run=dry_run,
    )

    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    total = len(filtered)

    async def apply_bounded(course: dict):
        """Applies the action to one course while holding a semaphore slot, then reports progress."""
        nonlocal completed
        async with semaphore:
            outcome = await apply_action_to_course(canvas, course, action=action, dry_run=dry_run)
        completed += 1
        if total:
            job.emit(
                "progress", completed=completed, total=total,
                pct=round(completed * 100 / total),
                desc=f"{'Previewing' if dry_run else 'Applying'} {action.value} "
                     f"({completed}/{total})",
            )
        return outcome

    if filtered:
        summary.outcomes = list(await asyncio.gather(*[apply_bounded(c) for c in filtered]))

    rows = [o.to_row() for o in summary.outcomes]
    stats = {
        "term_id": summary.term_id,
        "term_name": summary.term_name,
        "action": summary.action.value,
        "modality_filter": summary.modality_filter.value,
        "dry_run": summary.dry_run,
        "total_in_term": len(courses),
        "matched_filter": len(filtered),
        "counts": summary.counts,
    }
    metrics.record("total_in_term", len(courses))
    metrics.record("matched_filter", len(filtered))

    logger.info(
        "publish_courses %s complete: term=%r action=%s modality=%s counts=%s",
        job.id, summary.term_name, summary.action.value, summary.modality_filter.value, summary.counts,
    )

    failed = summary.counts.get("failed", 0)
    if failed:
        job.emit(
            "warning",
            message=f"{failed} course(s) failed — Canvas rejected the action "
                     f"(commonly: unpublishing a course with student submissions). "
                     f"See the results for detail.",
        )

    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot()}
