"""
Top-level orchestration for the Respondus settings audit — the function
submitted to :class:`elearning_shared.jobs.JobRegistry`.

Produces the same three-sheet shape as the reference tool: per-course
errors, per-item detail, and a one-row-per-course summary. Progress is
throttled the same way canvas_tab_auditor's is — roughly every 5% of
courses, not one event per course — since this tool audits potentially
hundreds of courses per term and makes several calls per course.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.respondus_settings.service import (
    DEFAULT_CONCURRENCY,
    CourseAuditResult,
    CourseInfo,
    RespondusSettingsService,
)

logger = logging.getLogger(__name__)


def _build_summary_row(result: CourseAuditResult) -> dict:
    """Build one Course Summary row: which kinds of Respondus items the course actually has."""
    existing_types = {item.item_type for item in result.items if item.exists}
    any_present = result.tab_visible or bool(existing_types)
    return {
        "sis_course_id": result.course.sis_course_id,
        "course_name": result.course.course_name,
        "any_present": any_present,
        "tab_enabled": result.tab_visible,
        "has_page": "Page" in existing_types,
        "has_file": "File" in existing_types,
        "has_link": "Link" in existing_types,
        "has_classic_quiz": "Classic Quiz" in existing_types,
        "has_new_quiz": "New Quiz" in existing_types,
    }


async def audit_courses(
    job: Job, svc: RespondusSettingsService, courses: list[CourseInfo], *, desc: str,
) -> list[CourseAuditResult]:
    """
    Audit every course concurrently, emitting a ``warning`` per course that
    failed and a ``progress`` event about every 5% of courses. Used by the
    audit and by the update's Prepare.
    """
    total = len(courses)
    job.emit("progress", completed=0, total=total, pct=0, desc=desc)
    results: list[CourseAuditResult] = []
    progress_step = max(1, total // 20)
    tasks = [asyncio.ensure_future(svc.audit_course(c)) for c in courses]
    try:
        for coro in asyncio.as_completed(tasks):
            result = await coro
            results.append(result)
            if result.error_message is not None:
                job.emit(
                    "warning",
                    message=(
                        f"Could not audit course {result.course.sis_course_id} "
                        f"({result.course.course_id}): {result.error_message}"
                    ),
                )
            completed = len(results)
            if completed % progress_step == 0 or completed == total:
                job.emit(
                    "progress", completed=completed, total=total,
                    pct=int(completed / total * 100), desc=desc,
                )
    finally:
        # On cancellation, stop the course audits still queued or in flight
        # instead of letting them keep calling Canvas in the background.
        for task in tasks:
            if not task.done():
                task.cancel()
    return results


async def run_respondus_audit(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute the full Respondus settings audit: list courses, check each
    one, assemble the three report sheets.

    Returns
    -------
    dict
        ``{"errors": [...], "items": [...], "summary": [...], "stats": {...}, "metrics": {...}}``.
        Becomes ``job.result``, exposed via the terminal SSE event and
        ``GET /{id}/rows`` (which returns the summary rows — see routes.py).
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    term_ids = request_data["term_ids"]
    delivery = request_data.get("delivery", "online")

    svc = RespondusSettingsService(
        canvas, account_id=settings.canvas_account_id, concurrency=DEFAULT_CONCURRENCY,
    )

    job.emit("start", message="Fetching courses...")
    courses = await svc.list_courses(term_ids, delivery)
    total = len(courses)

    if total == 0:
        logger.info("Respondus audit %s: no courses matched the given terms", job.id)
        return {
            "errors": [], "items": [], "summary": [],
            "stats": {"total_courses": 0, "courses_with_errors": 0, "api_errors": 0},
            "metrics": metrics.snapshot(),
        }

    results = await audit_courses(job, svc, courses, desc="Auditing courses")

    error_rows, item_rows, summary_rows = [], [], []
    api_error_count = 0
    courses_with_errors = 0
    for result in results:
        if result.error_message is not None:
            api_error_count += 1
            error_rows.append({
                "sis_course_id": result.course.sis_course_id,
                "course_name": result.course.course_name,
                "errors": [f"Audit failed: {result.error_message}"],
            })
            continue

        if result.errors:
            courses_with_errors += 1
            error_rows.append({
                "sis_course_id": result.course.sis_course_id,
                "course_name": result.course.course_name,
                "errors": result.errors,
            })
        for item in result.items:
            item_rows.append(item.to_row(result.course.sis_course_id))
        summary_rows.append(_build_summary_row(result))

    error_rows.sort(key=lambda r: r["course_name"])
    summary_rows.sort(key=lambda r: r["course_name"])

    stats = {
        "total_courses": total,
        "courses_with_errors": courses_with_errors,
        "api_errors": api_error_count,
    }
    metrics.record("total_courses", total)
    metrics.record("courses_with_errors", stats["courses_with_errors"])
    metrics.record("api_errors", api_error_count)

    logger.info(
        "Respondus audit %s complete: %d courses, %d with errors, %d API failures",
        job.id, total, stats["courses_with_errors"], api_error_count,
    )

    return {
        "errors": error_rows,
        "items": item_rows,
        "summary": summary_rows,
        "stats": stats,
        "metrics": metrics.snapshot(),
    }
