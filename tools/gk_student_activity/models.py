"""
Domain models for the GK student activity report.

Adapted from ol_student_activity's models: only the course, enrollment and
student shapes are needed, since this report has no grades, submissions or
analytics. ``Enrollment`` gains ``last_activity_at``, the field the whole
report hinges on.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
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
    A single student enrollment and when the student last did anything in
    the course.

    ``last_activity_at`` is Canvas's own per-enrollment timestamp of the
    student's most recent activity in the course; it is null until the
    student first opens the course. ``is_active`` checks
    ``enrollment_state`` rather than ``workflow_state`` for the same reason
    as ol_student_activity: a student deactivated through an SIS import
    comes back with ``enrollment_state=inactive`` but ``workflow_state=active``.
    """

    user_id: str
    course_id: str
    enrollment_state: str
    last_activity_at: str | None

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
            results.append(cls(
                user_id=str(uid),
                course_id=str(cid),
                enrollment_state=r.get("enrollment_state", "active"),
                last_activity_at=r.get("last_activity_at") or None,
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
