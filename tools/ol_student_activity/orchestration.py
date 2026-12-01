"""
Top-level orchestration for ol_student_activity.

The route submits ``run_ol_student_activity`` to the JobRegistry. It resolves
the term, then for each academic level runs the service-layer fetches in
order (courses -> enrollments -> assignments/analytics -> submissions ->
students/activity), merges them into report rows, and returns the result dict.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.ol_student_activity.config import settings as tool_settings
from tools.ol_student_activity.exceptions import TermResolutionError
from tools.ol_student_activity.service import (
    fetch_all_activity,
    fetch_all_enrollments,
    fetch_all_students,
    fetch_all_summaries,
    fetch_courses,
    fetch_filtered_submission_stats,
    fetch_valid_assignment_ids,
    merge_and_clean,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20
DEFAULT_SUBMISSION_CONCURRENCY = 5

LEVELS = ("undergrad", "grad")


async def list_terms(canvas: CanvasClient, *, account_id: int) -> list[dict]:
    """Fetch every enrollment term for the account, for the frontend's term dropdown."""
    return await canvas.get_paginated_json(f"/api/v1/accounts/{account_id}/terms")


async def resolve_term(
    canvas: CanvasClient, *, account_id: int, term_id: int | None, term_name: str | None,
) -> tuple[int, str]:
    """Resolve a Canvas enrollment term id and display name from either a numeric id or an exact name match."""
    terms = await list_terms(canvas, account_id=account_id)

    if term_id is not None:
        for t in terms:
            if t["id"] == term_id:
                return t["id"], t.get("name", str(term_id))
        raise TermResolutionError(f"No enrollment term found with id {term_id}")

    if term_name is not None:
        needle = term_name.strip().lower()
        matches = [t for t in terms if t.get("name", "").strip().lower() == needle]
        if not matches:
            close = [t.get("name", "") for t in terms if needle in t.get("name", "").strip().lower()]
            hint = f" Closest matches: {close}" if close else ""
            raise TermResolutionError(f"No enrollment term found with name '{term_name}'.{hint}")
        if len(matches) > 1:
            raise TermResolutionError(
                f"Multiple enrollment terms match '{term_name}': {[t['id'] for t in matches]}"
            )
        return matches[0]["id"], matches[0]["name"]

    raise TermResolutionError("Must supply either term_id or term_name")


async def _build_level_report(
    job: Job,
    canvas: CanvasClient,
    *,
    account_id: int,
    term_id: int,
    level: str,
    search_term: str,
    failing_threshold: float,
    concurrency: int,
    submission_concurrency: int,
    failures: list[dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """
    Build the report rows and exclusion rows for one academic level. Returns ([], []) if no
    courses match. Per-course/per-student Canvas failures are appended to ``failures``
    instead of stopping the run.
    """
    courses = await fetch_courses(
        canvas, account_id=account_id, term_id=term_id, level=level, search_term=search_term,
    )
    if not courses:
        logger.warning("No %s courses found for term %d.", level, term_id)
        return [], []

    job.emit("progress", message=f"Found {len(courses)} {level} course(s). Fetching enrollments...")
    enrollments = await fetch_all_enrollments(
        canvas, courses, concurrency=concurrency, failures=failures,
    )
    if not enrollments:
        logger.warning("No enrollments found for %s courses.", level)
        return [], []

    users_by_course: dict[str, set[str]] = {}
    for e in enrollments:
        users_by_course.setdefault(e.course_id, set()).add(e.user_id)

    job.emit(
        "progress",
        message=f"Fetching assignments, analytics, and activity for {len(courses)} {level} course(s)...",
    )
    valid_ids_by_course, names_by_course = await fetch_valid_assignment_ids(
        canvas, courses, concurrency=concurrency, failures=failures,
    )
    summaries = await fetch_all_summaries(
        canvas, courses, concurrency=concurrency, failures=failures,
    )

    job.emit(
        "progress",
        message=f"Fetching submission stats for {len(courses)} {level} course(s) "
                f"(this endpoint is the slowest — throttled separately)...",
    )
    submission_stats, exclusion_rows = await fetch_filtered_submission_stats(
        canvas, courses, valid_ids_by_course, names_by_course, users_by_course,
        concurrency=submission_concurrency, failures=failures,
    )

    unique_user_ids = list({e.user_id for e in enrollments})
    job.emit("progress", message=f"Fetching {len(unique_user_ids)} student profile(s) and activity...")
    students, activities = await _gather_students_and_activity(
        canvas, unique_user_ids, enrollments, concurrency=concurrency, failures=failures,
    )

    rows = merge_and_clean(
        courses, enrollments, submission_stats, summaries, students, activities,
        failing_threshold=failing_threshold,
    )
    for row in rows:
        row["level"] = level

    return rows, exclusion_rows


async def _gather_students_and_activity(canvas, unique_user_ids, enrollments, *, concurrency, failures=None):
    """Fetch students and activity concurrently with each other (each is independently concurrency-bounded internally)."""
    students, activities = await asyncio.gather(
        fetch_all_students(canvas, unique_user_ids, concurrency=concurrency, failures=failures),
        fetch_all_activity(canvas, enrollments, concurrency=concurrency, failures=failures),
    )
    return students, activities


def _summarize_failures(failures: list[dict]) -> tuple[dict[str, int], list[str]]:
    """
    Condense the raw failure list into (count per stage, SIS ids of courses whose enrollments
    failed). Those courses are missing from the report entirely, so the UI lists them by name.
    """
    by_stage: dict[str, int] = {}
    for f in failures:
        by_stage[f["stage"]] = by_stage.get(f["stage"], 0) + 1
    courses_failed = sorted({
        f["sis_course_id"] or f["course_id"] or ""
        for f in failures if f["stage"] == "enrollments"
    })
    return by_stage, courses_failed


async def run_ol_student_activity(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one report run: resolve the term, build the undergrad and/or
    grad report(s), and return combined rows plus exclusion rows.

    Returns
    -------
    dict
        ``{"rows": [...], "exclusions": [...], "stats": {...}, "metrics": {...}}``.
        ``rows`` carries a ``level`` field ("undergrad"/"grad") on every row
        so the xlsx download can split them back into separate sheets.

    A Canvas error on one course or student does not fail the job: it is
    counted in ``stats["failed_request_count"]`` / ``failures_by_stage``
    (and ``courses_failed`` when a whole course is missing) and announced
    with a ``warning`` event.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    term_id = request_data.get("term_id")
    term_name = request_data.get("term_name")
    level_filter = request_data.get("level", "both")
    concurrency = request_data.get("concurrency", DEFAULT_CONCURRENCY)
    submission_concurrency = request_data.get("submission_concurrency", DEFAULT_SUBMISSION_CONCURRENCY)
    search_term = request_data.get("search_term") or tool_settings.search_term
    failing_threshold = request_data.get("failing_threshold")
    if failing_threshold is None:
        failing_threshold = tool_settings.failing_threshold

    job.emit("start", message="Resolving enrollment term...")
    resolved_id, resolved_name = await resolve_term(
        canvas, account_id=account_id, term_id=term_id, term_name=term_name,
    )
    logger.info("Resolved term: id=%s name=%r", resolved_id, resolved_name)

    levels = list(LEVELS) if level_filter == "both" else [level_filter]

    all_rows: list[dict] = []
    all_exclusions: list[dict] = []
    all_failures: list[dict] = []
    counts_by_level: dict[str, int] = {}

    for level in levels:
        job.emit("progress", message=f"Building {level} report for term {resolved_name!r}...")
        level_failures: list[dict] = []
        rows, exclusions = await _build_level_report(
            job, canvas,
            account_id=account_id, term_id=resolved_id, level=level,
            search_term=search_term, failing_threshold=failing_threshold,
            concurrency=concurrency, submission_concurrency=submission_concurrency,
            failures=level_failures,
        )
        all_rows.extend(rows)
        all_exclusions.extend(exclusions)
        all_failures.extend(level_failures)
        counts_by_level[level] = len(rows)
        if level_failures:
            job.emit(
                "warning",
                message=f"{len(level_failures)} Canvas request(s) failed for {level} courses — "
                        f"affected rows may be missing or show zero counts.",
                failure_count=len(level_failures),
            )

    failing_count = sum(1 for r in all_rows if r.get("failing"))
    failures_by_stage, courses_failed = _summarize_failures(all_failures)

    stats = {
        "term_id": resolved_id,
        "term_name": resolved_name,
        "level_filter": level_filter,
        "search_term": search_term,
        "failing_threshold": failing_threshold,
        "row_count": len(all_rows),
        "counts_by_level": counts_by_level,
        "failing_count": failing_count,
        "excluded_assignment_count": len(all_exclusions),
        "failed_request_count": len(all_failures),
        "failures_by_stage": failures_by_stage,
        "courses_failed": courses_failed,
    }
    metrics.record("row_count", len(all_rows))

    logger.info(
        "ol_student_activity %s complete: term=%r counts=%s failing=%d",
        job.id, resolved_name, counts_by_level, failing_count,
    )

    if not all_rows:
        job.emit("warning", message="No report rows were produced — check the term and level filter.")

    return {
        "rows": all_rows,
        "exclusions": all_exclusions,
        "stats": stats,
        "metrics": metrics.snapshot(),
    }
