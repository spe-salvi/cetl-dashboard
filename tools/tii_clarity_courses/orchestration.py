"""
Top-level orchestration for tii_clarity_courses.

Fetches courses across every requested term, then scans them
concurrently for Turnitin Clarity (Writing/Standard) assignments —
matching canvas_string_search's asyncio.gather + Semaphore pattern
(per explicit user approval, over keeping the reference's sync
ThreadPoolExecutor pipeline), since this tool's Canvas I/O is pure REST
with no HTML scraping involved.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.tii_clarity_courses.config import settings as tool_settings
from tools.tii_clarity_courses.service import PER_PAGE, fetch_and_filter

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


def _resolve_client(env: str, canvas: CanvasClient) -> CanvasClient:
    """
    live -> the shared, DI-injected client (CANVAS_BASE_URL/CANVAS_TOKEN).
    beta -> a fresh client against CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA,
    sharing the injected client's connection pool and cache rather than
    opening a second one. Not owned (http_client is borrowed), so nothing
    needs closing afterward.
    """
    if env == "beta":
        return CanvasClient(
            base_url=tool_settings.canvas_base_url_beta,
            token=tool_settings.canvas_token_beta,
            cache=canvas._cache,
            http_client=canvas.http_client,
        )
    return canvas


def _course_label(course: dict) -> str:
    """Name a course for warnings and stats: its SIS ID when it has one, else its Canvas id."""
    return str(course.get("sis_course_id") or course.get("id"))


async def run_tii_clarity_courses(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one scan: fetch courses across the requested (or configured
    default) term list, scan each concurrently for Turnitin Clarity
    assignments, and return the matching rows.

    Returns
    -------
    dict
        ``{"rows": [...], "stats": {...}, "metrics": {...}}``.
    """
    metrics = RunMetrics()

    env = request_data.get("env", "live")
    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    # dict.fromkeys drops repeated term ids (keeping order) so a course is never scanned twice.
    terms = list(dict.fromkeys(request_data.get("terms") or tool_settings.terms))
    concurrency = request_data.get("concurrency") or tool_settings.max_workers

    client = _resolve_client(env, canvas)
    metrics.register_canvas_client(client)

    job.emit("start", message=f"Scanning {len(terms)} term(s) for courses...")

    all_courses: list[dict] = []
    terms_scanned = 0
    terms_failed: list[int] = []
    last_term_error: Exception | None = None
    for term_id in terms:
        try:
            courses = await client.get_paginated_json(
                f"/api/v1/accounts/{account_id}/courses",
                params={"enrollment_term_id": term_id, "per_page": PER_PAGE},
            )
        except Exception as exc:
            logger.error("Failed listing courses for term %s: %s", term_id, exc)
            terms_failed.append(term_id)
            last_term_error = exc
            job.emit("warning", message=f"Could not list courses for term {term_id}: {exc}")
            courses = []
        else:
            terms_scanned += 1
        all_courses.extend(courses)
        job.emit(
            "progress",
            phase="terms",
            terms_scanned=terms_scanned + len(terms_failed),
            terms_total=len(terms),
            courses_found=len(all_courses),
            desc=(
                f"Term {terms_scanned + len(terms_failed)}/{len(terms)}: "
                f"{len(all_courses)} course(s) so far"
            ),
        )

    # Every term failing almost always means bad credentials or account id;
    # fail the job rather than "succeed" with an empty report.
    if terms and len(terms_failed) == len(terms) and last_term_error is not None:
        raise last_term_error

    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    total_courses = len(all_courses)
    all_rows: list[dict] = []
    courses_failed: list[str] = []

    async def scan_one_course(course: dict) -> None:
        """Scan one course's assignments; a failure is recorded as a warning, never raised."""
        nonlocal completed
        try:
            async with semaphore:
                rows = await fetch_and_filter(client, course)
            all_rows.extend(rows)
        except Exception as exc:
            logger.error("Failed scanning course %s: %s", course.get("id"), exc)
            label = _course_label(course)
            courses_failed.append(label)
            job.emit("warning", message=f"Could not scan course {label}: {exc}")
        completed += 1
        job.emit(
            "progress",
            phase="courses",
            completed=completed,
            total=total_courses,
            pct=round(completed * 100 / total_courses) if total_courses else 100,
            desc=f"Scanned {completed}/{total_courses} course(s)",
        )

    if all_courses:
        await asyncio.gather(*[scan_one_course(c) for c in all_courses])

    stats = {
        "env": env,
        "terms": terms,
        "terms_scanned": terms_scanned,
        "terms_failed": terms_failed,
        "courses_found": total_courses,
        "courses_failed": courses_failed,
        "assignments_found": len(all_rows),
    }
    metrics.record("courses_found", total_courses)
    metrics.record("assignments_found", len(all_rows))

    logger.info(
        "tii_clarity_courses %s complete: %d term(s), %d course(s), %d assignment(s), "
        "%d term(s) failed, %d course(s) failed",
        job.id, terms_scanned, total_courses, len(all_rows),
        len(terms_failed), len(courses_failed),
    )

    if not all_rows:
        job.emit("warning", message="No Turnitin Clarity assignments were found.")

    return {"rows": all_rows, "stats": stats, "metrics": metrics.snapshot()}
