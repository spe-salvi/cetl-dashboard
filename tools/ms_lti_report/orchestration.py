"""Top-level orchestration for ms_lti_report.

``run_ms_lti_report`` is the job body the route submits to the JobRegistry:
it lists a term's courses, scans each one concurrently via ``service.scan_course``,
and returns the rows plus summary stats.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.ms_lti_report.config import settings as tool_settings
from tools.ms_lti_report.service import scan_course

logger = logging.getLogger(__name__)


def _resolve_client(env: str, canvas: CanvasClient) -> CanvasClient:
    """
    live -> the shared, DI-injected client (CANVAS_BASE_URL/CANVAS_TOKEN).
    beta -> a fresh client against CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA,
    sharing the injected client's connection pool and cache. Not owned
    (http_client is borrowed), so nothing needs closing afterward.
    """
    if env == "beta":
        return CanvasClient(
            base_url=tool_settings.canvas_base_url_beta,
            token=tool_settings.canvas_token_beta,
            cache=canvas._cache,
            http_client=canvas.http_client,
        )
    return canvas


async def run_ms_lti_report(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one scan: list the requested term's courses once, then check
    each concurrently for Microsoft OneNote/Office 365 LTI usage across
    tabs, module items, and assignments.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": {...}}``.
    """
    metrics = RunMetrics()

    env = request_data.get("env", "live")
    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    term_id = request_data.get("term_id")
    if not term_id:
        raise ValueError("term_id is required.")
    concurrency = request_data.get("concurrency") or tool_settings.max_workers

    client = _resolve_client(env, canvas)
    metrics.register_canvas_client(client)

    job.emit("start", message=f"Listing courses for term {term_id}...")

    courses = await client.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"enrollment_term_id": term_id},
    )

    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    total_courses = len(courses)
    all_rows: list[dict] = []
    failed_courses: list[str] = []
    matched_courses = 0

    async def scan_one(course: dict) -> None:
        """Scan one course under the semaphore and emit a progress event.

        A failure is logged, recorded in ``failed_courses`` and reported as a
        warning; it never aborts the rest of the batch.
        """
        nonlocal completed, matched_courses
        try:
            async with semaphore:
                rows = await scan_course(client, course)
            all_rows.extend(rows)
            if rows:
                matched_courses += 1
        except Exception as exc:
            label = str(course.get("sis_course_id") or course.get("id"))
            logger.error("Failed scanning course %s: %s", label, exc)
            failed_courses.append(label)
            job.emit("warning", message=f"Could not scan course {label}: {exc}")
        completed += 1
        job.emit(
            "progress",
            completed=completed,
            total=total_courses,
            pct=round(completed * 100 / total_courses) if total_courses else 100,
            desc=f"Scanned {completed}/{total_courses} course(s)",
        )

    if courses:
        await asyncio.gather(*[scan_one(c) for c in courses])

    stats = {
        "env": env,
        "term_id": term_id,
        "courses_found": total_courses,
        "types_found": len(all_rows),
        "courses_with_matches": matched_courses,
        "courses_failed": len(failed_courses),
    }
    metrics.record("courses_found", total_courses)
    metrics.record("types_found", len(all_rows))

    logger.info(
        "ms_lti_report %s complete: term=%s %d course(s) scanned, %d match(es), %d failed",
        job.id, term_id, total_courses, len(all_rows), len(failed_courses),
    )

    if not all_rows:
        job.emit("warning", message="No Microsoft OneNote/Office 365 LTI usage was found.")

    return {"rows": all_rows, "stats": stats, "metrics": metrics.snapshot()}
