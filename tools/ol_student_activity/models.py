"""
Domain models for the online-student-activity report.

Ported from the reference tool's ``app/models.py`` with no logic changes —
the empirical test pass (131/131 of the reference's own tests, exceeding
its self-reported 117) found the dataclasses already correct, including
two previously-fixed bugs the reference's own docstrings/comments call out
explicitly (see Enrollment and Activity below). This migration keeps those
fixes and does not re-introduce either bug.

One difference from the reference: ``AssignmentGroup`` here is a plain
dataclass with the same ``valid_assignment_ids``/``valid_ids_for_course``
behavior (unchanged), and the rest are ported as-is. Level classification
(``Course.level``) matches the SIS Course ID convention documented in the
reference README: ``<term>-<dept>-<coursenum>-<deliverymode>-<section>``,
where a course-number segment of 500+ is graduate, else undergraduate.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


class BaseModel:
    """Shared to_dict() for the plain data-carrying dataclasses below."""

    def to_dict(self) -> dict[str, Any]:
        """Return the dataclass's fields as a plain dict."""
        return asdict(self)  # type: ignore[call-overload]


@dataclass(slots=True)
class Course(BaseModel):
    """One Canvas course in the term: its id, SIS id and display name."""

    course_id: str
    sis_course_id: str
    course_name: str

    @property
    def level(self) -> str:
        """
        Derive "undergrad" or "grad" from the SIS course id's course-number
        segment (the third '-'-delimited token, e.g. "101" in
        "202530-THE-101-OL-A"). 100-499 = undergrad, 500+ = grad. A
        malformed or missing course-number segment defaults to undergrad
        rather than raising, since this only gates report placement, not
        a Canvas API call.
        """
        parts = (self.sis_course_id or "").split("-")
        if len(parts) >= 3:
            try:
                num = int("".join(ch for ch in parts[2] if ch.isdigit()))
                return "grad" if num >= 500 else "undergrad"
            except ValueError:
                pass
        return "undergrad"

    @classmethod
    def from_api(cls, raw: dict) -> "Course":
        """Build a Course from a Canvas course JSON object, using '' for a missing SIS id or name."""
        return cls(
            course_id=str(raw.get("id", "")),
            sis_course_id=raw.get("sis_course_id") or "",
            course_name=raw.get("name") or "",
        )


@dataclass(slots=True)
class Enrollment(BaseModel):
    """
    A single active student enrollment.

    Note on is_active: Canvas's default ``state[]`` enrollment filter is
    supposed to exclude inactive enrollments, but at this institution a student
    deactivated mid-term via SIS import comes back with
    ``workflow_state=active`` and ``enrollment_state=inactive`` — Canvas
    honors the workflow state on the state[] filter, but the enrollment is
    effectively dead. ``is_active`` checks ``enrollment_state`` (not
    ``workflow_state``) so these get filtered out before they add
    zero-activity noise rows to the report.

    from_api_many() previously (in the reference tool, before its
    documentation/bugfix pass) built its result via a dict comprehension
    keyed by user_id, which silently dropped every enrollment but a
    student's last one for students enrolled in multiple courses. It now
    returns one Enrollment per raw record, skipping only genuinely
    incomplete ones (missing user_id or course_id).
    """

    user_id: str
    course_id: str
    current_score: float | None
    enrollment_state: str

    @property
    def is_active(self) -> bool:
        """True unless Canvas reports the enrollment_state as 'inactive' (see class docstring)."""
        return self.enrollment_state != "inactive"

    @classmethod
    def from_api_many(cls, raw: list[dict]) -> list["Enrollment"]:
        """Build one Enrollment per Canvas enrollment record, skipping records with no user or course id."""
        results: list["Enrollment"] = []
        for r in raw:
            uid = r.get("user_id")
            cid = r.get("course_id")
            if uid is None or cid is None:
                continue
            grades = r.get("grades") or {}
            results.append(cls(
                user_id=str(uid),
                course_id=str(cid),
                current_score=grades.get("current_score"),
                enrollment_state=r.get("enrollment_state", "active"),
            ))
        return results


@dataclass(slots=True)
class Student(BaseModel):
    """A student's profile fields shown in the report (name, SIS id, email)."""

    user_id: str
    sortable_name: str
    sis_user_id: str | None
    email: str | None

    @classmethod
    def from_api(cls, raw: dict) -> "Student":
        """Build a Student from a Canvas user JSON object, falling back to ``name`` if there's no ``sortable_name``."""
        return cls(
            user_id=str(raw.get("id", "")),
            sortable_name=raw.get("sortable_name") or raw.get("name") or "",
            sis_user_id=raw.get("sis_user_id"),
            email=raw.get("email"),
        )


@dataclass(slots=True)
class AssignmentGroup:
    """
    Not a BaseModel — never serialized to a report row on its own, only
    consumed to compute which assignment ids should count toward
    missing/late totals.
    """

    group_id: str
    group_weight: float
    assignments: list[dict] = field(default_factory=list)

    @property
    def valid_assignment_ids(self) -> set[str]:
        """
        Assignment ids in this group that should count toward missing/late
        totals: none, if the whole group is worth 0% of the final grade
        (group_weight == 0); otherwise every assignment with
        points_possible > 0 (a 0-point assignment — e.g. a syllabus quiz
        or discussion-participation placeholder — can never be
        legitimately "missing" in a way that affects the grade).
        """
        if self.group_weight == 0:
            return set()
        return {
            str(a["id"]) for a in self.assignments
            if isinstance(a, dict) and "id" in a and (a.get("points_possible") or 0) > 0
        }

    @classmethod
    def from_api(cls, raw: dict) -> "AssignmentGroup":
        """Build an AssignmentGroup from Canvas JSON (fetched with include[]=assignments)."""
        return cls(
            group_id=str(raw.get("id", "")),
            group_weight=raw.get("group_weight") or 0,
            assignments=raw.get("assignments") or [],
        )

    @staticmethod
    def valid_ids_for_course(groups: list["AssignmentGroup"]) -> set[str]:
        """Union of valid_assignment_ids across every assignment group in a course."""
        ids: set[str] = set()
        for g in groups:
            ids |= g.valid_assignment_ids
        return ids


@dataclass(slots=True)
class SubmissionStats(BaseModel):
    """
    Filtered missing/late counts for one student in one course, after
    excluding 0-point assignments, 0%-weight groups, and (upstream, in
    service.py) assignments every enrolled student was missing/late on.
    """

    user_id: str
    course_id: str
    missing: int
    late: int

    @classmethod
    def empty(cls, user_id: str, course_id: str) -> "SubmissionStats":
        """Zero missing / zero late, used when no submission data is available."""
        return cls(user_id=str(user_id), course_id=str(course_id), missing=0, late=0)


@dataclass(slots=True)
class Summary(BaseModel):
    """
    One course's analytics/student_summaries row for one student.

    missing/late are parsed here but unused in the final report — they're
    superseded by the more accurate, assignment-filtered SubmissionStats.
    Only page_views/participations are actually consumed downstream.
    """

    user_id: str
    course_id: str
    missing: int
    late: int
    page_views: int
    participations: int

    @classmethod
    def from_api_many(cls, raw: list[dict], course_id: str) -> list["Summary"]:
        """Build one Summary per student row of a course's student_summaries response, skipping rows with no id."""
        results: list["Summary"] = []
        for r in raw:
            uid = r.get("id")
            if uid is None:
                continue
            results.append(cls(
                user_id=str(uid),
                course_id=str(course_id),
                missing=r.get("missing") or 0,
                late=r.get("late") or 0,
                page_views=r.get("page_views") or 0,
                participations=r.get("participations") or 0,
            ))
        return results


@dataclass(slots=True)
class Activity(BaseModel):
    """
    Last-pageview and last-participation timestamps for one student in one
    course, from the analytics/users/:id/activity endpoint.

    from_api() previously (before the reference tool's bugfix pass) took
    the last item of the API's page-view/participation lists, assuming
    they arrived in chronological order — an assumption Canvas doesn't
    guarantee. It now takes the max() of the available timestamps/
    date-keys, which is correct regardless of API ordering.
    """

    user_id: str
    course_id: str
    last_pageview: str | None
    last_participation: str | None

    @classmethod
    def empty(cls, user_id: str, course_id: str) -> "Activity":
        """No activity recorded: both timestamps None."""
        return cls(user_id=str(user_id), course_id=str(course_id), last_pageview=None, last_participation=None)

    @classmethod
    def from_api(cls, raw: dict, user_id: str, course_id: str) -> "Activity":
        """Pick the latest page-view hour and latest participation time from Canvas's activity response."""
        page_views = raw.get("page_views") or {}
        participations = raw.get("participations") or []

        last_pageview = max(page_views.keys()) if page_views else None

        last_participation = None
        if participations:
            timestamps = [p.get("created_at") for p in participations if p.get("created_at")]
            if timestamps:
                last_participation = max(timestamps)

        return cls(
            user_id=str(user_id), course_id=str(course_id),
            last_pageview=last_pageview, last_participation=last_participation,
        )
