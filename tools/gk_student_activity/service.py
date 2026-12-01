"""
Fetch + filter pipeline for the GK student activity report.

Adapted from ol_student_activity's service layer, keeping its course,
enrollment and student fetchers and its failure handling, and dropping
everything grade- and analytics-related. "No activity" comes straight from
each enrollment's ``last_activity_at``, so the only per-student request is
the profile lookup (for email), and only for students who make the report.

Failure handling: every per-course / per-student fetch catches Canvas
errors (``CanvasApiError``) and network errors (``httpx.TransportError``,
raised once the shared client's retries are used up) so one bad course
never fails the whole run. Each such failure is appended to the optional
``failures`` list the caller passes in; orchestration turns that list
into a warning event and stats fields.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.gk_student_activity.models import Course, Enrollment, Student

logger = logging.getLogger(__name__)

EXCLUDED_NAME_SUBSTRING = "Student, Test"

# Errors a single per-course / per-student request may raise that should be
# reported rather than allowed to fail the whole run.
ITEM_ERRORS = (CanvasApiError, httpx.TransportError)

# Courses taken as a pair, keyed by the course folded into its partner. The
# CHM-115 lab goes with the CHM-110 lecture, so a student in both is reported
# once, under CHM-110.
PAIRED_COURSES = {"CHM-115": "CHM-110"}


def _record_failure(
    failures: list[dict] | None,
    stage: str,
    error: BaseException,
    *,
    course: Course | None = None,
    user_id: str | None = None,
) -> None:
    """Append one failed request to the caller's ``failures`` list (if it passed one), noting the stage and which course/student it was for."""
    if failures is None:
        return
    failures.append({
        "stage": stage,
        "course_id": course.course_id if course else None,
        "sis_course_id": course.sis_course_id if course else None,
        "user_id": user_id,
        "error": str(error) or error.__class__.__name__,
    })


async def fetch_courses(
    canvas: CanvasClient,
    *,
    account_id: int,
    term_id: int,
    search_term: str,
) -> list[Course]:
    """
    Fetch every course in the given term, then keep those whose SIS course
    id contains ``search_term``.

    Canvas's own ``search_term`` param is deliberately not used: it matches
    course name as well as SIS id, and its pagination has been seen to break
    on large result sets (see ol_student_activity's service.fetch_courses).
    """
    raw = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"enrollment_term_id": term_id, "per_page": 100},
    )
    courses = [Course.from_api(r) for r in raw]
    return [c for c in courses if search_term in c.sis_course_id]


async def fetch_all_enrollments(
    canvas: CanvasClient,
    courses: list[Course],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> list[Enrollment]:
    """
    Fetch active student enrollments for every course, concurrently, flattened into one list.
    A course whose enrollments can't be fetched contributes no rows and is recorded in ``failures``.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(course: Course) -> list[Enrollment]:
        """Fetch one course's student enrollments, keeping only active ones; [] on a Canvas/network error."""
        async with sem:
            try:
                raw = await canvas.get_paginated_json(
                    f"/api/v1/courses/{course.course_id}/enrollments",
                    params={"role": "StudentEnrollment", "per_page": 100},
                )
            except ITEM_ERRORS as e:
                logger.error("Failed enrollments for course %s: %s", course.course_id, e)
                _record_failure(failures, "enrollments", e, course=course)
                return []
        return [e for e in Enrollment.from_api_many(raw) if e.is_active]

    results = await asyncio.gather(*[fetch(c) for c in courses])
    return [e for batch in results for e in batch]


def paired_course_ids(courses: list[Course]) -> dict[str, str]:
    """
    Map each paired course's id to its partner's id (see ``PAIRED_COURSES``).

    The partner is the course whose SIS id is the same apart from the course
    code, e.g. ``202620-CHM-115-GK`` -> ``202620-CHM-110-GK``. A paired course
    whose partner isn't in this run is left alone.
    """
    ids_by_sis = {c.sis_course_id: c.course_id for c in courses}
    aliases: dict[str, str] = {}
    for c in courses:
        for code, partner in PAIRED_COURSES.items():
            if f"-{code}-" in f"-{c.sis_course_id}-":
                partner_sis = f"-{c.sis_course_id}-".replace(f"-{code}-", f"-{partner}-")[1:-1]
                if partner_sis in ids_by_sis:
                    aliases[c.course_id] = ids_by_sis[partner_sis]
    return aliases


def find_inactive(
    enrollments: list[Enrollment],
    aliases: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    """
    Return the (user_id, course_id) pairs with no recorded activity, in first-seen order.

    A student enrolled in the same course twice (e.g. two cross-listed
    sections) is one pair, and counts as active if any of those enrollments
    has a ``last_activity_at``. ``aliases`` (from ``paired_course_ids``) folds
    a paired course into its partner the same way.
    """
    aliases = aliases or {}
    seen: dict[tuple[str, str], bool] = {}
    for e in enrollments:
        key = (e.user_id, aliases.get(e.course_id, e.course_id))
        seen[key] = seen.get(key, False) or bool(e.last_activity_at)
    return [key for key, active in seen.items() if not active]


async def fetch_all_students(
    canvas: CanvasClient,
    user_ids: list[str],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> list[Student]:
    """
    Fetch profile data for every unique student, concurrently. Failures are dropped rather than
    raised, so the run continues; a dropped student's rows are left out of the report
    (build_rows needs a name), so each failure is recorded in ``failures``.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(user_id: str) -> Student | None:
        """Fetch one student's profile; None on a Canvas/network error."""
        async with sem:
            try:
                raw = await canvas.get_json(f"/api/v1/users/{user_id}")
                return Student.from_api(raw)
            except ITEM_ERRORS as e:
                logger.warning("Could not fetch student %s: %s", user_id, e)
                _record_failure(failures, "students", e, user_id=user_id)
                return None

    results = await asyncio.gather(*[fetch(uid) for uid in user_ids])
    return [s for s in results if s is not None]


def build_rows(
    courses: list[Course],
    inactive: list[tuple[str, str]],
    students: list[Student],
) -> list[dict]:
    """
    Turn the inactive (user_id, course_id) pairs into report rows, sorted by
    student so each student's courses sit together. Drops rows with no
    student name or course SIS id, and Canvas's built-in Test Student.
    """
    courses_by_id = {c.course_id: c for c in courses}
    students_by_id = {s.user_id: s for s in students}

    rows: list[dict] = []
    for user_id, course_id in inactive:
        course = courses_by_id.get(course_id)
        student = students_by_id.get(user_id)
        if not course or not student or not course.sis_course_id or not student.sortable_name:
            continue
        if EXCLUDED_NAME_SUBSTRING in student.sortable_name:
            continue
        rows.append({
            "sortable_name": student.sortable_name,
            "sis_user_id": student.sis_user_id,
            "email": student.email,
            "sis_course_id": course.sis_course_id,
            "course_name": course.course_name,
        })

    # SIS user id separates two students with the same name.
    rows.sort(key=lambda r: (r["sortable_name"].lower(), r["sis_user_id"] or "", r["sis_course_id"]))
    return rows
