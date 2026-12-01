"""
Core fetch + compute pipeline for the online-student-activity report.

Ported from the reference tool's ``app/canvas_client.py`` + ``app/report_
service.py``, with two structural changes:

  1. The reference's own aiohttp-based CanvasClient (custom pagination,
     retry, rate-limit handling) is dropped in favor of
     ``elearning_shared.clients.canvas_client.CanvasClient`` — which, as
     part of this migration, had its ``paginate()`` fixed to match the
     reference's own hard-won offset-pagination workaround (see
     CONVENTIONS.md and the shared client's docstring). The
     institution-specific ``/accounts/:id/courses`` broken-Link.next bug
     the reference worked around locally is now fixed once, centrally,
     for every tool.
  2. The reference's merge/clean stage used pandas DataFrames throughout
     ``report_service.py``. This migration keeps the same join semantics
     (left join onto enrollments; same exclusion rules for the Test
     Student and UNV-800 placeholder course; same "failing" definition)
     but does the merge in plain Python dicts, keyed by (user_id,
     course_id) or user_id/course_id alone. pandas is used only where the
     dashboard's convention already puts it — xlsx generation in
     routes.py.

Concurrency: two tiers, matching the reference's MAX_WORKERS /
SUBMISSION_WORKERS split — the submissions endpoint returns all of a
course's submission data in one call and is the heaviest, most
429-prone endpoint, so it gets a tighter semaphore than the rest.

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
from collections import defaultdict

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.ol_student_activity.models import (
    Activity, AssignmentGroup, Course, Enrollment,
    Student, SubmissionStats, Summary,
)

logger = logging.getLogger(__name__)

FINAL_COLUMNS = [
    "sortable_name", "sis_user_id", "email",
    "sis_course_id", "course_name",
    "current_score", "failing",
    "missing", "late", "page_views", "participations",
    "last_pageview", "last_participation",
]

EXCLUDED_NAME_SUBSTRING = "Student, Test"
EXCLUDED_SIS_SUBSTRING = "UNV-800"

# Errors a single per-course / per-student request may raise that should be
# reported rather than allowed to fail the whole run.
ITEM_ERRORS = (CanvasApiError, httpx.TransportError)


def _record_failure(
    failures: list[dict] | None,
    stage: str,
    error: BaseException,
    *,
    course: Course | None = None,
    course_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """Append one failed request to the caller's ``failures`` list (if it passed one), noting the stage and which course/student it was for."""
    if failures is None:
        return
    failures.append({
        "stage": stage,
        "course_id": course.course_id if course else course_id,
        "sis_course_id": course.sis_course_id if course else None,
        "user_id": user_id,
        "error": str(error) or error.__class__.__name__,
    })


# ------------------------------------------------------------------ #
# Fetch: courses                                                       #
# ------------------------------------------------------------------ #

async def fetch_courses(
    canvas: CanvasClient,
    *,
    account_id: int,
    term_id: int,
    level: str,
    search_term: str,
) -> list[Course]:
    """
    Fetch every course in the given term, then filter locally to those
    whose SIS course id contains ``search_term`` and which classify as
    the requested academic level.

    We deliberately do NOT pass Canvas's ``search_term`` param — when the
    search matches many courses (as "-OL-" does, every online section in
    a term), Canvas's search-result pagination has been observed to emit
    a malformed Link header on the last real page (filters dropped,
    per_page reset to 10). The shared CanvasClient.paginate() now guards
    against exactly this for offset-style endpoints (see its docstring),
    but fetching the term unfiltered and filtering the SIS id locally
    avoids relying on Canvas's own search matching at all, which — per
    the reference tool's notes — also differs semantically from a plain
    substring check (Canvas's search_term matches course name OR SIS id;
    the local filter is SIS-id-only, which is the correct behavior for
    This institution's naming convention).
    """
    raw = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"enrollment_term_id": term_id, "per_page": 100},
    )
    courses = [Course.from_api(r) for r in raw]
    return [c for c in courses if c.level == level and search_term in c.sis_course_id]


# ------------------------------------------------------------------ #
# Fetch: enrollments                                                   #
# ------------------------------------------------------------------ #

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
                    params={"role": "StudentEnrollment"},
                )
            except ITEM_ERRORS as e:
                logger.error("Failed enrollments for course %s: %s", course.course_id, e)
                _record_failure(failures, "enrollments", e, course=course)
                return []
        return [e for e in Enrollment.from_api_many(raw) if e.is_active]

    results = await asyncio.gather(*[fetch(c) for c in courses])
    return [e for batch in results for e in batch]


# ------------------------------------------------------------------ #
# Fetch: assignment groups -> valid assignment ids + names               #
# ------------------------------------------------------------------ #

async def fetch_valid_assignment_ids(
    canvas: CanvasClient,
    courses: list[Course],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> tuple[dict[str, set[str]], dict[str, dict[str, str]]]:
    """
    Returns (valid_ids_by_course, names_by_course): the gradable assignment
    ids per course, and an id->name map per course (used to label excluded
    assignments in the FilteredAssignments sheet). A failed course gets an
    empty id set (so its missing/late counts come out 0) and is recorded in ``failures``.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(course: Course) -> tuple[str, set[str], dict[str, str]]:
        """Fetch one course's assignment groups and work out which assignments count toward missing/late."""
        async with sem:
            try:
                raw = await canvas.get_paginated_json(
                    f"/api/v1/courses/{course.course_id}/assignment_groups",
                    params={"include[]": "assignments"},
                )
            except ITEM_ERRORS as e:
                logger.error("Failed assignment groups for course %s: %s", course.course_id, e)
                _record_failure(failures, "assignment_groups", e, course=course)
                return course.course_id, set(), {}

        groups = [AssignmentGroup.from_api(g) for g in raw]
        valid_ids = AssignmentGroup.valid_ids_for_course(groups)
        names = {
            str(a["id"]): a.get("name", f"id={a['id']}")
            for g in groups for a in g.assignments
            if isinstance(a, dict) and "id" in a
        }
        return course.course_id, valid_ids, names

    results = await asyncio.gather(*[fetch(c) for c in courses])
    valid_ids_by_course = {r[0]: r[1] for r in results}
    names_by_course = {r[0]: r[2] for r in results}
    return valid_ids_by_course, names_by_course


# ------------------------------------------------------------------ #
# Fetch + compute: submission stats                                     #
# ------------------------------------------------------------------ #

def compute_submission_stats(
    course_id: str,
    grouped_submissions: list[dict],
    valid_assignment_ids: set[str],
    enrolled_user_ids: set[str],
) -> tuple[list[SubmissionStats], set[str]]:
    """
    Compute filtered missing/late counts from a grouped submissions
    response, and the set of assignment ids excluded because every
    enrolled student was missing or late on them (reported on the
    FilteredAssignments sheet).
    """
    if not grouped_submissions:
        return (
            [SubmissionStats.empty(uid, course_id) for uid in enrolled_user_ids],
            set(),
        )

    subs_by_assignment: dict[str, list[dict]] = defaultdict(list)
    for student_group in grouped_submissions:
        # Only active enrollees count toward "everyone missed it" — Canvas also
        # returns submissions for inactive/dropped students.
        if str(student_group.get("user_id", "")) not in enrolled_user_ids:
            continue
        for sub in student_group.get("submissions", []):
            aid = str(sub.get("assignment_id", ""))
            if aid in valid_assignment_ids:
                subs_by_assignment[aid].append(sub)

    total = len(enrolled_user_ids)
    universal_exclusions: set[str] = set()
    if total > 1:
        for aid, subs in subs_by_assignment.items():
            if len(subs) >= total and all(s.get("missing") or s.get("late") for s in subs):
                universal_exclusions.add(aid)

    final_valid = valid_assignment_ids - universal_exclusions

    stats: list[SubmissionStats] = []
    seen_users: set[str] = set()

    for student_group in grouped_submissions:
        uid = str(student_group.get("user_id", ""))
        if uid not in enrolled_user_ids:
            continue
        seen_users.add(uid)
        subs = [
            s for s in student_group.get("submissions", [])
            if str(s.get("assignment_id", "")) in final_valid
        ]
        stats.append(SubmissionStats(
            user_id=uid, course_id=str(course_id),
            missing=sum(1 for s in subs if s.get("missing")),
            late=sum(1 for s in subs if s.get("late")),
        ))

    for uid in enrolled_user_ids - seen_users:
        stats.append(SubmissionStats.empty(uid, course_id))

    return stats, universal_exclusions


async def fetch_filtered_submission_stats(
    canvas: CanvasClient,
    courses: list[Course],
    valid_ids_by_course: dict[str, set[str]],
    names_by_course: dict[str, dict[str, str]],
    users_by_course: dict[str, set[str]],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> tuple[list[SubmissionStats], list[dict]]:
    """
    Fetch and filter missing/late submission counts for every course,
    bounded by a (typically tighter) submissions-specific concurrency
    limit. Returns (all_stats, exclusion_rows) — exclusion_rows is a
    plain list of dicts ready for the FilteredAssignments sheet. A failed
    course gets zero counts for its students and is recorded in ``failures``.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(course: Course) -> tuple[list[SubmissionStats], set[str]]:
        """Fetch one course's grouped submissions and turn them into per-student missing/late counts."""
        async with sem:
            try:
                raw = await canvas.get_paginated_json(
                    f"/api/v1/courses/{course.course_id}/students/submissions",
                    params={"student_ids[]": "all", "grouped": "true"},
                )
                return compute_submission_stats(
                    course_id=course.course_id,
                    grouped_submissions=raw,
                    valid_assignment_ids=valid_ids_by_course.get(course.course_id, set()),
                    enrolled_user_ids=users_by_course.get(course.course_id, set()),
                )
            except ITEM_ERRORS as e:
                logger.error("Failed submissions for course %s: %s", course.course_id, e)
                _record_failure(failures, "submissions", e, course=course)
                return (
                    [SubmissionStats.empty(uid, course.course_id)
                     for uid in users_by_course.get(course.course_id, set())],
                    set(),
                )

    results = await asyncio.gather(*[fetch(c) for c in courses])

    all_stats: list[SubmissionStats] = []
    exclusion_rows: list[dict] = []
    for course, (stats, excluded_ids) in zip(courses, results):
        all_stats.extend(stats)
        names = names_by_course.get(course.course_id, {})
        total = len(users_by_course.get(course.course_id, set()))
        for aid in excluded_ids:
            exclusion_rows.append({
                "sis_course_id": course.sis_course_id,
                "course_name": course.course_name,
                "assignment_name": names.get(aid, f"id={aid}"),
                "total_students": total,
            })

    return all_stats, exclusion_rows


# ------------------------------------------------------------------ #
# Fetch: analytics summaries, students, activity                        #
# ------------------------------------------------------------------ #

async def fetch_all_summaries(
    canvas: CanvasClient,
    courses: list[Course],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> list[Summary]:
    """
    Fetch each course's student_summaries analytics endpoint, concurrently. A 404 (no analytics
    data) is expected and quiet; any other error is recorded in ``failures`` and the course's page
    views/participations come out 0.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(course: Course) -> list[Summary]:
        """Fetch one course's per-student page-view/participation totals; [] on 404 or error."""
        async with sem:
            try:
                raw = await canvas.get_paginated_json(
                    f"/api/v1/courses/{course.course_id}/analytics/student_summaries",
                )
                return Summary.from_api_many(raw, course.course_id)
            except ITEM_ERRORS as e:
                if getattr(e, "status_code", None) != 404:
                    logger.error("Failed summaries for course %s: %s", course.course_id, e)
                    _record_failure(failures, "summaries", e, course=course)
                return []

    results = await asyncio.gather(*[fetch(c) for c in courses])
    return [s for batch in results for s in batch]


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
    (merge_and_clean needs a name), so each failure is recorded in ``failures``.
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


async def fetch_all_activity(
    canvas: CanvasClient,
    enrollments: list[Enrollment],
    *,
    concurrency: int,
    failures: list[dict] | None = None,
) -> list[Activity]:
    """
    Fetch per-student, per-course activity data, concurrently. A 404 (no activity recorded) is
    expected and falls back to an empty Activity; other errors also fall back to empty but are
    recorded in ``failures``.
    """
    sem = asyncio.Semaphore(concurrency)

    async def fetch(enrollment: Enrollment) -> Activity:
        """Fetch one student's last page view / participation in one course."""
        async with sem:
            try:
                raw = await canvas.get_json(
                    f"/api/v1/courses/{enrollment.course_id}"
                    f"/analytics/users/{enrollment.user_id}/activity"
                )
                return Activity.from_api(raw, enrollment.user_id, enrollment.course_id)
            except ITEM_ERRORS as e:
                if getattr(e, "status_code", None) != 404:
                    logger.warning(
                        "Could not fetch activity for user %s course %s: %s",
                        enrollment.user_id, enrollment.course_id, e,
                    )
                    _record_failure(
                        failures, "activity", e,
                        course_id=enrollment.course_id, user_id=enrollment.user_id,
                    )
                return Activity.empty(enrollment.user_id, enrollment.course_id)

    return list(await asyncio.gather(*[fetch(e) for e in enrollments]))


# ------------------------------------------------------------------ #
# Merge & clean (pure Python — no pandas until xlsx export)             #
# ------------------------------------------------------------------ #

def merge_and_clean(
    courses: list[Course],
    enrollments: list[Enrollment],
    submission_stats: list[SubmissionStats],
    summaries: list[Summary],
    students: list[Student],
    activities: list[Activity],
    *,
    failing_threshold: float,
) -> list[dict]:
    """
    Left-join every fetched dataset onto enrollments (one row per active
    student-course enrollment), coerce numeric fields, derive the
    "failing" flag, and drop rows that shouldn't appear in the final
    report (no name/course id, Canvas's built-in Test Student, or the
    UNV-800 placeholder course).

    Note on "failing": a current_score of exactly 0 is NOT flagged as
    failing (the check is 0 < score < failing_threshold). Missing scores
    are treated as 0 below, so a literal 0% and "no grades posted yet"
    are indistinguishable by this point — treating exact 0 as "not
    failing" avoids flagging every ungraded student in the first weeks of
    a term. Ported unchanged from the reference.
    """
    courses_by_id = {c.course_id: c for c in courses}
    students_by_id = {s.user_id: s for s in students}
    stats_by_key = {(s.user_id, s.course_id): s for s in submission_stats}
    summaries_by_key = {(s.user_id, s.course_id): s for s in summaries}
    activities_by_key = {(a.user_id, a.course_id): a for a in activities}

    rows: list[dict] = []
    for e in enrollments:
        course = courses_by_id.get(e.course_id)
        student = students_by_id.get(e.user_id)
        stats = stats_by_key.get((e.user_id, e.course_id))
        summary = summaries_by_key.get((e.user_id, e.course_id))
        activity = activities_by_key.get((e.user_id, e.course_id))

        sortable_name = student.sortable_name if student else ""
        sis_course_id = course.sis_course_id if course else ""

        if not sortable_name or not sis_course_id:
            continue
        if EXCLUDED_NAME_SUBSTRING in sortable_name:
            continue
        if EXCLUDED_SIS_SUBSTRING in sis_course_id:
            continue

        current_score = _to_number(e.current_score)
        missing = stats.missing if stats else 0
        late = stats.late if stats else 0
        page_views = summary.page_views if summary else 0
        participations = summary.participations if summary else 0

        failing = 0 < current_score < failing_threshold

        rows.append({
            "sortable_name": sortable_name,
            "sis_user_id": student.sis_user_id if student else None,
            "email": student.email if student else None,
            "sis_course_id": sis_course_id,
            "course_name": course.course_name if course else "",
            "current_score": current_score,
            "failing": failing,
            "missing": missing,
            "late": late,
            "page_views": page_views,
            "participations": participations,
            "last_pageview": activity.last_pageview if activity else None,
            "last_participation": activity.last_participation if activity else None,
        })

    return rows


def _to_number(value) -> float:
    """Coerce a possibly-None/non-numeric value to a float, defaulting to 0.0 — matches the reference's pandas to_numeric(errors='coerce').fillna(0)."""
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
