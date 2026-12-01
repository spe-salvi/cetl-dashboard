"""
Domain models for the Canvas tab auditor.

Carried over from the standalone reference tool essentially unchanged —
these are the tool's own data shape, not something the shared package
has an opinion about. ``ToolStatus`` stays its own three-state enum
(ENABLED/DISABLED/ERROR) rather than folding into the boolean
``has_accommodation`` pattern ``accommodations_audit`` uses; different
domain, no reason to force a shared shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ToolStatus(Enum):
    """Whether a course tab/tool was found enabled, disabled, or errored while checking."""

    ENABLED = "Yes"
    DISABLED = "No"
    ERROR = "Error"


@dataclass
class CourseInfo:
    """Minimal course identity needed for the report — no term/enrollment detail."""

    course_id: int
    sis_id: str
    course_name: str
    course_code: str


@dataclass
class AuditResult:
    """One course's outcome for the audited tool."""

    course: CourseInfo
    status: ToolStatus
    error: str | None = None

    def to_row(self) -> dict:
        """Flatten to the dict shape used for job results and the Excel report."""
        return {
            "course_id": self.course.course_id,
            "sis_id": self.course.sis_id,
            "course_code": self.course.course_code,
            "course_name": self.course.course_name,
            "status": self.status.value,
            "error": self.error,
        }


@dataclass
class AuditStats:
    """Summary counts for a completed run."""

    total_courses: int = 0
    courses_enabled: int = 0
    courses_disabled: int = 0
    errors: int = 0

    @property
    def success_rate(self) -> float:
        """Percentage of courses checked without error (not the enabled rate)."""
        if self.total_courses == 0:
            return 0.0
        return (self.total_courses - self.errors) / self.total_courses * 100

    @classmethod
    def from_results(cls, results: list[AuditResult]) -> "AuditStats":
        """Count how many results landed in each status."""
        return cls(
            total_courses=len(results),
            courses_enabled=sum(1 for r in results if r.status == ToolStatus.ENABLED),
            courses_disabled=sum(1 for r in results if r.status == ToolStatus.DISABLED),
            errors=sum(1 for r in results if r.status == ToolStatus.ERROR),
        )
