"""
Filtering, segmentation logic for readygo_feed.

Ported near-verbatim from the reference's app/models.py + app/service.py
(pure Python, no I/O, no pandas — CSV building happens at the routes.py
edge, matching this repo's convention of keeping pandas out of service
logic). One documented bugfix carried forward: the reference's own
``filter_by_code()`` docstring says "exactly one of blocked or required"
but the original ``if/elif`` silently ignored ``required`` if both were
passed — fixed there to actually raise ``ValueError``, and that fix is
kept here.

Segment profiles by semester type (chosen from the term's name by
``semester_type_for_term``):

  fa-sp (3 segments):
    grad_ol_one   — graduate courses in the first 8-week session (-OL-1)
    grad_ol_two   — graduate courses in the second 8-week session (-OL-2)
    ol_long       — all long-semester courses, grad and undergrad combined
                    (excludes -OL-1, -OL-2, and UNV-800)

  summer (5 segments):
    grad_ol_one       — graduate -OL-1
    grad_ol_two       — graduate -OL-2
    undergrad_ol_one  — undergraduate -OL-1
    undergrad_ol_two  — undergraduate -OL-2
    ol_long           — all long-semester courses combined (same filter as fa-sp)

ReadyGo feed column template:
    sisCourseIds, lmsCourseIds, lmsUserIds, sisUserIds,
    customStartDate, customEndDate
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

logger = logging.getLogger(__name__)

SemesterType = Literal["fa-sp", "summer"]

READYGO_COLUMNS = [
    "sisCourseIds", "lmsCourseIds", "lmsUserIds", "sisUserIds",
    "customStartDate", "customEndDate",
]


@dataclass
class Course:
    """The course fields the feed needs, parsed from a Canvas course."""

    course_id: int
    course_code: str
    sis_course_id: str | None
    teacher_count: int = 0
    student_count: int = 0

    @classmethod
    def from_api(cls, data: dict) -> "Course":
        """
        Parse a single course payload (GET /accounts/:id/courses) into a
        Course. The listing's own ``teachers``/``total_students`` are read
        if present (missing or null counts as zero), but orchestration
        replaces both counts with active-enrollment counts before filtering.
        """
        return cls(
            course_id=data["id"],
            course_code=data.get("course_code") or "",
            sis_course_id=data.get("sis_course_id"),
            teacher_count=len(data.get("teachers") or []),
            student_count=data.get("total_students") or 0,
        )

    @property
    def has_people(self) -> bool:
        """True if at least one teacher or student is enrolled (orchestration sets the counts from active enrollments only)."""
        return self.teacher_count > 0 or self.student_count > 0

    @property
    def level(self) -> str | None:
        """
        Derive 'undergrad' or 'grad' from the course code.
        Expects a code like 'THE-101-OL-1A' where the second or third
        dash-separated segment is the course number.
        """
        parts = self.course_code.split("-")
        if len(parts) < 2:
            return None
        for part in parts[1:3]:
            try:
                return "grad" if int(part) >= 500 else "undergrad"
            except ValueError:
                continue
        return None


@dataclass
class Segment:
    """One named group of courses that ships as its own CSV."""

    label: str
    courses: list[Course]


# ── Filtering ──────────────────────────────────────────────────────────────

def split_by_people(courses: list[Course]) -> tuple[list[Course], list[Course]]:
    """
    Split courses into (populated, empty). A course is populated if it has
    at least one active teacher or student; a teacher with zero students counts.
    Empty courses are left out of the feed entirely.
    """
    populated, empty = [], []
    for course in courses:
        (populated if course.has_people else empty).append(course)
    return populated, empty


def split_by_level(courses: list[Course]) -> tuple[list[Course], list[Course]]:
    """Split courses into (grad, undergrad) based on course number."""
    grad, undergrad = [], []
    for course in courses:
        level = course.level
        if level == "grad":
            grad.append(course)
        elif level == "undergrad":
            undergrad.append(course)
        else:
            logger.debug("Could not determine level for: %s", course.course_code)
    return grad, undergrad


def filter_by_code(
    courses: list[Course],
    blocked: list[str] | None = None,
    required: list[str] | None = None,
) -> list[Course]:
    """
    Return courses matching the filter criteria.

    blocked:  exclude any course whose code contains any of these strings
    required: include only courses whose code contains at least one of these
    Exactly one of blocked or required must be provided — passing both or
    neither raises ValueError rather than silently ignoring one of them.
    """
    if bool(blocked) == bool(required):
        raise ValueError("filter_by_code: pass exactly one of blocked or required.")

    result = []
    for course in courses:
        code = course.course_code
        if blocked:
            if not any(b in code for b in blocked):
                result.append(course)
        else:
            if any(r in code for r in required):
                result.append(course)
    return result


# ── Segments ───────────────────────────────────────────────────────────────

def semester_type_for_term(term_name: str | None) -> SemesterType:
    """
    The segment profile for a Canvas term, read from its name: a term
    whose name contains "summer" (any case) is summer; every other term,
    including one with no name, is fa-sp.
    """
    return "summer" if "summer" in (term_name or "").lower() else "fa-sp"


def build_segments(courses: list[Course], semester_type: SemesterType) -> list[Segment]:
    """
    Divide the full course list into the ReadyGo feed segments appropriate
    for the given semester type.
    """
    grad, undergrad = split_by_level(courses)

    ol_long = filter_by_code(courses, blocked=["-OL-1", "-OL-2", "UNV-800"])

    if semester_type == "summer":
        return [
            Segment("grad_ol_one",      filter_by_code(grad,     required=["-OL-1"])),
            Segment("grad_ol_two",      filter_by_code(grad,     required=["-OL-2"])),
            Segment("undergrad_ol_one", filter_by_code(undergrad, required=["-OL-1"])),
            Segment("undergrad_ol_two", filter_by_code(undergrad, required=["-OL-2"])),
            Segment("ol_long",          ol_long),
        ]
    else:  # fa-sp
        return [
            Segment("grad_ol_one", filter_by_code(grad, required=["-OL-1"])),
            Segment("grad_ol_two", filter_by_code(grad, required=["-OL-2"])),
            Segment("ol_long",     ol_long),
        ]


def segment_rows(segment: Segment) -> list[dict]:
    """Segment courses as ReadyGo-column-shaped rows (only sisCourseIds is populated)."""
    return [
        {
            "sisCourseIds": c.sis_course_id or "",
            "lmsCourseIds": "",
            "lmsUserIds": "",
            "sisUserIds": "",
            "customStartDate": "",
            "customEndDate": "",
        }
        for c in segment.courses
    ]


# ── Changes since the previous run ─────────────────────────────────────────

CHANGE_COLUMNS = ["change", "sisCourseIds", "courseCode", "canvasCourseId"]


def segment_changes(previous: list[dict], current: list[Course]) -> list[dict]:
    """
    Rows listing how one segment differs from the same segment in the
    previous run of the same term: ``added`` for courses now in it that
    weren't before, ``removed`` for courses that were in it and no longer are.

    `previous` is the segment's course list as saved by history.py
    (``course_id``, ``course_code``, ``sis_course_id``). A course is
    matched on its Canvas id *and* SIS id, so a course whose SIS id changed
    shows as the old id removed and the new one added (the feed itself is
    keyed on SIS ids). Added rows come first, each group sorted by course code.
    """
    def key(course_id, sis_id):
        return (course_id, sis_id or "")

    before = {key(p.get("course_id"), p.get("sis_course_id")): p for p in previous}
    now = {key(c.course_id, c.sis_course_id): c for c in current}

    added = [
        {
            "change": "added",
            "sisCourseIds": c.sis_course_id or "",
            "courseCode": c.course_code,
            "canvasCourseId": c.course_id,
        }
        for k, c in now.items() if k not in before
    ]
    removed = [
        {
            "change": "removed",
            "sisCourseIds": p.get("sis_course_id") or "",
            "courseCode": p.get("course_code") or "",
            "canvasCourseId": p.get("course_id"),
        }
        for k, p in before.items() if k not in now
    ]
    by_code = lambda r: (r["courseCode"], r["sisCourseIds"])  # noqa: E731
    return sorted(added, key=by_code) + sorted(removed, key=by_code)
