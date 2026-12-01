"""
Core service for publish_courses.

Bulk publish or unpublish every course in a Canvas enrollment term,
optionally restricted to online or on-ground sections.

Ported from the reference script with no logic changes — the empirical
synthetic test pass on the reference code (classify_modality's SIS-pattern
matching, has_enrollments's safe-default-on-missing-keys behavior, and the
critical check ordering inside apply_action_to_course) found no bugs. The
reference's own aiohttp-based CanvasClient is not ported: it duplicated
retry/pagination/error-mapping logic already centralized in
``elearning_shared.clients.canvas_client.CanvasClient``, which gained
generic write (PUT/POST/DELETE) support as part of this migration since
publish_courses is the first write tool in the suite.

Safety notes (unchanged from the reference):
    - "unpublish" uses Canvas's course 'claim' event, which only succeeds on
      courses with no student submissions. Courses that fail this
      transition are recorded as FAILED, not silently skipped.
    - "publish" skips any course with zero students and zero teachers
      enrolled — recorded as SKIPPED, not FAILED, since no API call is
      attempted. See has_enrollments().
    - Modality is classified from sis_course_id using a configurable
      pattern (default: the "-OL-" token convention). Courses with no
      sis_course_id are treated as on-ground.
"""

from __future__ import annotations

import logging
import re

from elearning_shared.clients.canvas_client import CanvasClient

from tools.publish_courses.exceptions import TermResolutionError
from tools.publish_courses.models import Action, CourseOutcome, Modality, OutcomeStatus

logger = logging.getLogger(__name__)

DEFAULT_ONLINE_SIS_PATTERN = r"-OL-"


def classify_modality(sis_course_id: str | None, online_pattern: re.Pattern[str]) -> Modality:
    """Classify a single course as ONLINE or ON_GROUND from its SIS course id.

    A course counts as ONLINE if ``online_pattern`` (by default the "-OL-"
    token convention) is found anywhere in its SIS course id. Everything
    else — including courses with no SIS course id at all — is treated as
    ON_GROUND. This is a binary classifier by design: ``Modality.ALL`` is
    only ever a filter value, never assigned to a course.
    """
    if sis_course_id and online_pattern.search(sis_course_id):
        return Modality.ONLINE
    return Modality.ON_GROUND


def course_matches_filter(course_modality: Modality, requested: Modality) -> bool:
    """Decide whether a course's modality satisfies the requested filter."""
    return requested == Modality.ALL or course_modality == requested


def has_enrollments(course: dict) -> bool:
    """Check whether a course has at least one teacher or one student.

    This is the guard that stops a publish action from making an empty
    shell course visible to nobody. Relies on ``total_students``/
    ``teachers`` already being present on the course dict (requested via
    include[] in ``PublishCoursesService.get_courses_for_term``), so this
    does no API calls of its own.

    Missing keys are treated as "no one is enrolled" — the safe default
    for a function that gates publishing.
    """
    total_students = course.get("total_students") or 0
    teachers = course.get("teachers") or []
    return total_students > 0 or len(teachers) > 0


async def apply_action_to_course(
    canvas: CanvasClient,
    course: dict,
    *,
    action: Action,
    dry_run: bool,
) -> CourseOutcome:
    """Publish or unpublish a single course, applying every safety guard.

    Never raises — every path, including a Canvas API failure, returns a
    CourseOutcome, so one course's failure can never abort the rest of a
    batch. Checks run in this order, first match wins:

      1. Already in the target state -> SKIPPED, no API call.
      2. Publishing an empty course (no students, no teacher) -> SKIPPED,
         no API call. See has_enrollments().
      3. dry_run is set -> DRY_RUN, no API call, reports what *would*
         have been sent.
      4. Otherwise, actually call Canvas. Success -> SUCCESS. Canvas
         rejecting the call (e.g. "claim" on a course with submissions)
         -> FAILED, with the error message preserved in ``detail``.
    """
    course_id = course["id"]
    name = course.get("name", "")
    sis_course_id = course.get("sis_course_id")
    previous_state = course.get("workflow_state", "unknown")
    event = "offer" if action is Action.PUBLISH else "claim"

    target_state = "available" if action is Action.PUBLISH else "unpublished"
    if previous_state == target_state:
        return CourseOutcome(
            course_id=course_id, sis_course_id=sis_course_id, name=name,
            previous_state=previous_state, action=action,
            status=OutcomeStatus.SKIPPED, detail="already in target state",
        )

    if action is Action.PUBLISH and not has_enrollments(course):
        return CourseOutcome(
            course_id=course_id, sis_course_id=sis_course_id, name=name,
            previous_state=previous_state, action=action,
            status=OutcomeStatus.SKIPPED,
            detail="no enrollments (0 students, 0 teachers)",
        )

    if dry_run:
        return CourseOutcome(
            course_id=course_id, sis_course_id=sis_course_id, name=name,
            previous_state=previous_state, action=action,
            status=OutcomeStatus.DRY_RUN, detail=f"would send event='{event}'",
        )

    try:
        await canvas.request_json(
            "PUT", f"/api/v1/courses/{course_id}", data={"course[event]": event},
        )
        return CourseOutcome(
            course_id=course_id, sis_course_id=sis_course_id, name=name,
            previous_state=previous_state, action=action,
            status=OutcomeStatus.SUCCESS,
        )
    except Exception as exc:  # noqa: BLE001 — every failure becomes a FAILED outcome, never a raise
        logger.error("Failed to %s course %s (%s): %s", action.value, course_id, name, exc)
        return CourseOutcome(
            course_id=course_id, sis_course_id=sis_course_id, name=name,
            previous_state=previous_state, action=action,
            status=OutcomeStatus.FAILED, detail=str(exc),
        )


class PublishCoursesService:
    """Looks up terms and courses in one Canvas account. It only reads; the write happens in apply_action_to_course."""

    def __init__(self, canvas: CanvasClient, *, account_id: int) -> None:
        """Remember the Canvas client and which account to look in."""
        self._canvas = canvas
        self._account_id = account_id

    async def list_terms(self) -> list[dict]:
        """Fetch every enrollment term for the configured account.

        Backs the ``GET /api/publish_courses/terms`` helper endpoint, which
        lets the frontend populate a term dropdown without the user needing
        to know a term's numeric id ahead of time.
        """
        return await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/terms",
        )

    async def resolve_term(
        self, *, term_id: int | None, term_name: str | None,
    ) -> tuple[int, str]:
        """Resolve a Canvas enrollment term id and display name.

        Exactly one of ``term_id``/``term_name`` should be provided. Always
        calls Canvas's terms endpoint rather than trusting a caller-supplied
        id blindly, so a bad id or name typo is caught here with a clear
        error instead of surfacing as a confusing 404 later.
        """
        if term_id is not None:
            terms = await self.list_terms()
            for t in terms:
                if t["id"] == term_id:
                    return t["id"], t.get("name", str(term_id))
            raise TermResolutionError(f"No enrollment term found with id {term_id}")

        if term_name is not None:
            terms = await self.list_terms()
            needle = term_name.strip().lower()
            matches = [t for t in terms if t.get("name", "").strip().lower() == needle]
            if not matches:
                close = [
                    t.get("name", "") for t in terms
                    if needle in t.get("name", "").strip().lower()
                ]
                hint = f" Closest matches: {close}" if close else ""
                raise TermResolutionError(
                    f"No enrollment term found with name '{term_name}'.{hint}"
                )
            if len(matches) > 1:
                raise TermResolutionError(
                    f"Multiple enrollment terms match '{term_name}': "
                    f"{[t['id'] for t in matches]}"
                )
            return matches[0]["id"], matches[0]["name"]

        raise TermResolutionError("Must supply either term_id or term_name")

    async def get_courses_for_term(self, term_id: int) -> list[dict]:
        """Fetch every course in one enrollment term, with enrollment counts included.

        Requests total_students and teachers via include[] so
        has_enrollments() can decide whether a course is empty without a
        second API call per course.
        """
        return await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={
                "enrollment_term_id": term_id,
                "per_page": 100,
                "include[]": ["total_students", "teachers"],
            },
        )
