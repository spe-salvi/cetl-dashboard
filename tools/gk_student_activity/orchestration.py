"""
Top-level orchestration for gk_student_activity.

The route submits ``run_gk_student_activity`` to the JobRegistry. It resolves
the term, finds the term's GK courses, fetches their student enrollments,
keeps the students with no activity in the course, looks up those students'
profiles, adds their parents' emails from the stored Slate file (if one has
been uploaded; see parents.py), and returns the report rows.
"""

from __future__ import annotations

import logging
import re

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.gk_student_activity import parents
from tools.gk_student_activity.config import settings as tool_settings
from tools.gk_student_activity.exceptions import TermResolutionError
from tools.gk_student_activity.service import (
    build_rows,
    fetch_all_enrollments,
    fetch_all_students,
    fetch_courses,
    find_inactive,
    paired_course_ids,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20

# GK courses only run in the spring, so the term dropdown only offers spring terms.
_SPRING = re.compile(r"\bspring\b", re.IGNORECASE)


async def list_terms(canvas: CanvasClient, *, account_id: int) -> list[dict]:
    """Fetch every enrollment term for the account."""
    return await canvas.get_paginated_json(f"/api/v1/accounts/{account_id}/terms")


def spring_terms(terms: list[dict]) -> list[dict]:
    """Keep the terms with "Spring" in their name, newest start date first (undated terms last)."""
    spring = [t for t in terms if _SPRING.search(t.get("name") or "")]
    dated = sorted((t for t in spring if t.get("start_at")), key=lambda t: t["start_at"], reverse=True)
    return dated + [t for t in spring if not t.get("start_at")]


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


async def run_gk_student_activity(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one report run and return
    ``{"rows": [...], "stats": {...}, "metrics": {...}}``.

    A Canvas error on one course or student does not fail the job: it is
    counted in ``stats["failed_request_count"]`` / ``failures_by_stage``
    (and ``courses_failed`` when a whole course is missing) and announced
    with a ``warning`` event.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    concurrency = request_data.get("concurrency", DEFAULT_CONCURRENCY)
    search_term = request_data.get("search_term") or tool_settings.search_term

    job.emit("start", message="Resolving enrollment term...")
    term_id, term_name = await resolve_term(
        canvas, account_id=account_id,
        term_id=request_data.get("term_id"), term_name=request_data.get("term_name"),
    )
    logger.info("Resolved term: id=%s name=%r", term_id, term_name)

    job.emit("progress", message=f"Finding {search_term} courses in {term_name}...")
    courses = await fetch_courses(
        canvas, account_id=account_id, term_id=term_id, search_term=search_term,
    )

    failures: list[dict] = []
    rows: list[dict] = []
    student_count = 0

    if courses:
        job.emit("progress", message=f"Found {len(courses)} course(s). Fetching enrollments...")
        enrollments = await fetch_all_enrollments(
            canvas, courses, concurrency=concurrency, failures=failures,
        )
        aliases = paired_course_ids(courses)
        student_count = len({(e.user_id, aliases.get(e.course_id, e.course_id)) for e in enrollments})
        inactive = find_inactive(enrollments, aliases)

        user_ids = list(dict.fromkeys(uid for uid, _ in inactive))
        if user_ids:
            job.emit("progress", message=f"Fetching {len(user_ids)} student profile(s)...")
            students = await fetch_all_students(
                canvas, user_ids, concurrency=concurrency, failures=failures,
            )
            rows = build_rows(courses, inactive, students)
    else:
        logger.warning("No %s courses found for term %d.", search_term, term_id)
        job.emit("warning", message=f"No courses with {search_term} in their SIS id were found in {term_name}.")

    parent_lookup = None
    try:
        parent_lookup = parents.load()
    except parents.ParentFileError as e:
        logger.warning("Stored parent file is unreadable: %s", e)
        job.emit("warning", message=f"The stored parent email file couldn't be read: {e}")
    parents_matched, parents_unmatched = parents.attach(rows, parent_lookup)

    if failures:
        job.emit(
            "warning",
            message=f"{len(failures)} Canvas request(s) failed; affected students may be missing.",
            failure_count=len(failures),
        )

    failures_by_stage, courses_failed = _summarize_failures(failures)
    stats = {
        "term_id": term_id,
        "term_name": term_name,
        "search_term": search_term,
        "course_count": len(courses),
        "student_count": student_count,
        "row_count": len(rows),
        "failed_request_count": len(failures),
        "failures_by_stage": failures_by_stage,
        "courses_failed": courses_failed,
        "parent_file_loaded": parent_lookup is not None,
        "parents_matched": parents_matched,
        "parents_unmatched": parents_unmatched,
    }
    metrics.record("row_count", len(rows))

    logger.info(
        "gk_student_activity %s complete: term=%r courses=%d students=%d no_activity=%d",
        job.id, term_name, len(courses), student_count, len(rows),
    )

    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot()}
