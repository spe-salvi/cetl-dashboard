"""
Top-level orchestration for readygo_feed.

The job body submitted by routes.py: lists the term's matching courses from
Canvas (read-only), hands them to service.py for segmenting, and returns
the segments plus run stats for the routes to serve as CSVs.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.readygo_feed import history
from tools.readygo_feed.config import settings as tool_settings
from tools.readygo_feed.service import (
    Course,
    build_segments,
    segment_changes,
    segment_rows,
    semester_type_for_term,
    split_by_people,
)

logger = logging.getLogger(__name__)

# Canvas defaults to 10 per page; ask for its maximum to keep request counts low.
PER_PAGE = 100

# How many per-course enrollment checks run against Canvas at once.
ENROLLMENT_CHECK_CONCURRENCY = 8

# Only these enrollment types count as people in a course. Student View
# test students are a separate type (StudentViewEnrollment), so they never count.
COUNTED_ENROLLMENT_TYPES = ["TeacherEnrollment", "StudentEnrollment"]


async def _count_active_people(client: CanvasClient, courses: list[Course]) -> None:
    """
    Set each course's teacher and student counts from its *active*
    enrollments only.

    Invited (not yet accepted), inactive (deactivated), concluded and
    rejected enrollments don't count. The course listing can't be trusted
    for this: ``with_enrollments=true`` counts every state, and
    ``include[]=teachers`` lists deactivated teachers too. So every course
    gets one enrollments call, filtered to ``state[]=active``.
    """
    semaphore = asyncio.Semaphore(ENROLLMENT_CHECK_CONCURRENCY)

    async def count(course: Course) -> None:
        async with semaphore:
            enrollments = await client.get_paginated_json(
                f"/api/v1/courses/{course.course_id}/enrollments",
                params={
                    "type[]": COUNTED_ENROLLMENT_TYPES,
                    "state[]": ["active"],
                    "per_page": PER_PAGE,
                },
            )
        # Canvas's state filter is trusted, but re-check each row so a stray
        # non-active enrollment can never count.
        active = [e for e in enrollments if e.get("enrollment_state", "active") == "active"]
        course.teacher_count = sum(e.get("type") == "TeacherEnrollment" for e in active)
        course.student_count = sum(e.get("type") == "StudentEnrollment" for e in active)

    await asyncio.gather(*(count(c) for c in courses))


async def run_readygo_feed(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Execute one feed-generation run: fetch the term's matching online
    courses, drop any with no active teacher and no active student, split by grad/undergrad, and divide into the ReadyGo
    segments appropriate for the term (summer if its name says Summer,
    otherwise fall/spring).

    If an earlier run of the same term (same account and search term) was
    saved, each segment also gets ``changes``: the courses added to and
    removed from it since that run. Every finished run is then saved as the
    one the next run of the term compares with (see history.py).

    Returns
    -------
    dict
        ``{"segments": [{"label", "count", "rows", "changes"?}, ...],
        "stats": {..., "compared_with": {"run_at", "job_id"} | None},
        "metrics": {...}}``.
    """
    metrics = RunMetrics()

    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    term_id = request_data.get("term_id") or tool_settings.default_term
    if not term_id:
        raise ValueError(
            "term_id is required (no request term_id and no READYGO_DEFAULT_TERM configured)."
        )
    search_term = request_data.get("search_term") or tool_settings.search_term

    metrics.register_canvas_client(canvas)

    # The term's name decides the segment profile (a Summer term gets the
    # five summer segments), so staff never have to pick it separately.
    term = await canvas.get_json(f"/api/v1/accounts/{account_id}/terms/{term_id}")
    term_name = term.get("name") if isinstance(term, dict) else None
    semester_type = semester_type_for_term(term_name)

    job.emit(
        "start",
        message=f"Fetching courses for {term_name or f'term {term_id}'} ({search_term})...",
    )

    raw_courses = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={
            "search_term": search_term,
            "enrollment_term_id": term_id,
            # Narrows the list to courses with any enrollment at all; Canvas
            # counts every state here, so _count_active_people decides who counts.
            "with_enrollments": "true",
            "per_page": PER_PAGE,
        },
    )
    fetched = [Course.from_api(c) for c in raw_courses if c.get("id")]
    await _count_active_people(canvas, fetched)
    courses, empty = split_by_people(fetched)
    if empty:
        logger.info(
            "readygo_feed %s skipped %d course(s) with no active teacher or student: %s",
            job.id, len(empty), ", ".join(c.course_code for c in empty),
        )

    job.emit(
        "progress",
        completed=1, total=2, pct=50,
        desc=(
            f"Fetched {len(fetched)} course(s); skipped {len(empty)} with no "
            f"active teacher or student; building segments..."
        ),
    )

    segments = build_segments(courses, semester_type=semester_type)

    # Compare with the last run of this same term (never another term), if
    # there was one: each segment then also carries its list of changes.
    previous = history.load_previous(account_id, term_id, search_term)
    segment_payloads = []
    for seg in segments:
        payload = {"label": seg.label, "count": len(seg.courses), "rows": segment_rows(seg)}
        if previous is not None:
            change_rows = segment_changes(previous["segments"].get(seg.label, []), seg.courses)
            payload["changes"] = {
                "rows": change_rows,
                "added": sum(r["change"] == "added" for r in change_rows),
                "removed": sum(r["change"] == "removed" for r in change_rows),
            }
        segment_payloads.append(payload)

    job.emit(
        "progress",
        completed=2, total=2, pct=100,
        desc=f"Built {len(segment_payloads)} segment(s).",
    )

    stats = {
        "term_id": term_id,
        "term_name": term_name,
        "semester_type": semester_type,
        "search_term": search_term,
        "total_courses": len(courses),
        "skipped_empty": len(empty),
        "segments": [{"label": s["label"], "count": s["count"]} for s in segment_payloads],
        "compared_with": (
            {"run_at": previous.get("run_at"), "job_id": previous.get("job_id")}
            if previous is not None else None
        ),
    }
    metrics.record("total_courses", len(courses))

    logger.info(
        "readygo_feed %s complete: term=%s semester_type=%s %d course(s), %d segment(s)",
        job.id, term_id, semester_type, len(courses), len(segment_payloads),
    )

    if not courses:
        job.emit("warning", message="No matching courses were found for this term.")

    # This run becomes the one the next run of the term is compared with.
    # A failed save only costs the next run its comparison, so it is logged
    # rather than failing a run whose files are already built.
    try:
        history.save_run(history.build_snapshot(
            job_id=job.id,
            run_at=job.created_at.isoformat(),
            account_id=account_id,
            term_id=term_id,
            term_name=term_name,
            search_term=search_term,
            semester_type=semester_type,
            segments=segments,
        ))
    except OSError:
        logger.exception("readygo_feed %s: could not save run history", job.id)

    return {"segments": segment_payloads, "stats": stats, "metrics": metrics.snapshot()}
