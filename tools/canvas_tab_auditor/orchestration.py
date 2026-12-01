"""
Top-level orchestration for the tab audit — the function submitted to
:class:`elearning_shared.jobs.JobRegistry`.

Much shorter than ``accommodations_audit``'s equivalent: one Canvas
entity type, one check, no per-user/per-engine fan-out. The one thing
worth getting right is progress reporting — with potentially thousands
of courses, emitting a job event per course would flood the SSE stream,
so progress is throttled to roughly every 5%.
"""

from __future__ import annotations

import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.canvas_tab_auditor.models import AuditResult, AuditStats
from tools.canvas_tab_auditor.service import TabAuditService

logger = logging.getLogger(__name__)


async def run_tab_audit(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute the full tab audit: list courses, check each one, report.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": <RunMetrics.snapshot()>}``.
        Becomes ``job.result``, exposed via the terminal SSE event and
        ``GET /{id}/rows``.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    tool_name = request_data["tool_name"]
    term_ids = request_data.get("term_ids")
    concurrency = request_data.get("concurrency", 20)

    svc = TabAuditService(
        canvas, account_id=settings.canvas_account_id, concurrency=concurrency,
    )

    job.emit("start", message="Fetching courses...")
    courses = await svc.list_courses(term_ids)
    total = len(courses)

    if total == 0:
        logger.info("Tab audit %s: no courses matched the given scope", job.id)
        empty_stats = AuditStats()
        return {
            "rows": [],
            "stats": {
                "tool_name": tool_name,
                "total_courses": empty_stats.total_courses,
                "courses_enabled": empty_stats.courses_enabled,
                "courses_disabled": empty_stats.courses_disabled,
                "errors": empty_stats.errors,
                "success_rate": round(empty_stats.success_rate, 1),
            },
            "metrics": metrics.snapshot(),
        }

    job.emit("progress", completed=0, total=total, pct=0, desc=f'Auditing for "{tool_name}"')

    results: list[AuditResult] = []
    progress_step = max(1, total // 20)  # ~5% increments, not one event per course
    async for result in svc.audit_courses(courses, tool_name):
        results.append(result)
        completed = len(results)
        if completed % progress_step == 0 or completed == total:
            job.emit(
                "progress",
                completed=completed,
                total=total,
                pct=int(completed / total * 100),
                desc=f'Auditing for "{tool_name}"',
            )

    stats = AuditStats.from_results(results)
    metrics.record("total_courses", stats.total_courses)
    metrics.record("courses_enabled", stats.courses_enabled)
    metrics.record("courses_disabled", stats.courses_disabled)
    metrics.record("errors", stats.errors)

    # Stable order for the report — completion order is otherwise arbitrary.
    results.sort(key=lambda r: r.course.course_name)
    rows = [r.to_row() for r in results]

    logger.info(
        "Tab audit %s complete: %d courses, %d enabled, %d disabled, %d errors",
        job.id, stats.total_courses, stats.courses_enabled,
        stats.courses_disabled, stats.errors,
    )

    return {
        "rows": rows,
        "stats": {
            "tool_name": tool_name,
            "total_courses": stats.total_courses,
            "courses_enabled": stats.courses_enabled,
            "courses_disabled": stats.courses_disabled,
            "errors": stats.errors,
            "success_rate": round(stats.success_rate, 1),
        },
        "metrics": metrics.snapshot(),
    }
