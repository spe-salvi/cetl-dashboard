"""
Domain models for the publish_courses bulk publish/unpublish tool.

Ported from the reference script with no logic changes to the four enums/
dataclasses below. The reference's ``CourseRecord`` dataclass was dropped
during migration — it was explicitly unused (a documented placeholder for a
typed course view that was never wired up; the reference code works
directly off raw Canvas course dicts throughout), so it carried across no
behavior worth preserving.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class Modality(str, Enum):
    """The course-delivery filter a run can be scoped to.

    ONLINE and ON_GROUND are assigned per-course by classify_modality() in
    service.py, based on the course's SIS course id. ALL is a special
    "don't filter" value — no course is ever classified as ALL.
    """

    ONLINE = "online"
    ON_GROUND = "onground"
    ALL = "all"


class Action(str, Enum):
    """The two operations this tool can perform on a course."""

    PUBLISH = "publish"
    UNPUBLISH = "unpublish"


class OutcomeStatus(str, Enum):
    """The four possible results of attempting an action on one course.

    SUCCESS: The Canvas API call was made and succeeded.
    SKIPPED: No API call was made because it wasn't needed or wasn't safe
        (already in the target state, or — for publish — no enrollments).
    FAILED: The Canvas API call was made and Canvas rejected it (e.g.
        unpublishing a course with student submissions).
    DRY_RUN: No API call was made because dry_run was set; this reports
        what *would* have happened.
    """

    SUCCESS = "success"
    SKIPPED = "skipped"
    FAILED = "failed"
    DRY_RUN = "dry_run"


@dataclass(slots=True)
class CourseOutcome:
    """The result of attempting one action (publish/unpublish) on one course.

    One of these is created for every course apply_action_to_course()
    processes, regardless of whether anything actually changed — this is
    the record type written to the results table / xlsx download, one row
    per instance.
    """

    course_id: int
    sis_course_id: str | None
    name: str
    previous_state: str
    action: Action
    status: OutcomeStatus
    detail: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_row(self) -> dict:
        """Turns this outcome into the plain dict used for the results table and Excel rows."""
        return {
            "course_id": self.course_id,
            "sis_course_id": self.sis_course_id or "",
            "name": self.name,
            "previous_state": self.previous_state,
            "action": self.action.value,
            "status": self.status.value,
            "detail": self.detail,
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class RunSummary:
    """The aggregate result of one full publish_courses run.

    Built up by orchestration.run_publish_courses(): created with the
    resolved term and run parameters, then its ``outcomes`` list is
    populated with one CourseOutcome per course that was in scope.
    """

    term_id: int
    term_name: str
    action: Action
    modality_filter: Modality
    dry_run: bool
    outcomes: list[CourseOutcome] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        """Tally outcomes by status, for a quick end-of-run summary."""
        out: dict[str, int] = {}
        for o in self.outcomes:
            out[o.status.value] = out.get(o.status.value, 0) + 1
        return out
