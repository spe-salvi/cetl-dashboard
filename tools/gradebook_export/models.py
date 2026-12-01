"""
Plain dataclasses for gradebook_export.

Ported from the reference's ``app/models.py`` with no logic changes.
``Progress.workflow_state`` is a ``str, Enum`` subclass — every place it
gets interpolated into a message must use ``.value`` explicitly (see
``service.py``'s ``poll_until_done``), matching a documented historical
fix from the reference README: without it, an f-string renders
``"ProgressState.FAILED"`` instead of ``"failed"``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class ProgressState(str, Enum):
    """Workflow states returned by GET /api/v1/progress/:id"""
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class WorkflowState(str, Enum):
    """Canvas course states; the export asks for 'available' (published) courses and drops 'deleted' ones."""

    UNPUBLISHED = "unpublished"
    AVAILABLE = "available"
    COMPLETED = "completed"
    DELETED = "deleted"


@dataclass
class Course:
    """Minimal Canvas Course representation. Maps to GET /api/v1/accounts/:id/courses"""

    id: int
    name: str
    course_code: str
    account_id: int
    workflow_state: WorkflowState = WorkflowState.AVAILABLE
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    sis_course_id: Optional[str] = None
    term_id: Optional[int] = None

    @classmethod
    def from_api(cls, data: dict) -> "Course":
        """Parse a single course payload (as returned by GET /accounts/:id/courses) into a Course."""
        def _dt(val: str | None) -> datetime | None:
            """Parse a Canvas ISO timestamp (trailing Z stripped) into a datetime, or None if absent."""
            return datetime.fromisoformat(val.rstrip("Z")) if val else None

        return cls(
            id=int(data["id"]),
            name=data.get("name", ""),
            course_code=data.get("course_code", ""),
            account_id=int(data.get("account_id", 0)),
            workflow_state=WorkflowState(
                data.get("workflow_state", WorkflowState.AVAILABLE)
            ),
            start_at=_dt(data.get("start_at")),
            end_at=_dt(data.get("end_at")),
            sis_course_id=data.get("sis_course_id"),
            term_id=data.get("enrollment_term_id"),
        )

    @property
    def safe_name(self) -> str:
        """Filesystem-safe version of the course name for use as a filename."""
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.name).strip()


@dataclass
class GradebookJobResponse:
    """The JSON body returned by POST /courses/:id/gradebook_csv."""

    attachment_id: int
    progress_id: int
    filename: str

    @classmethod
    def from_api(cls, data: dict) -> "GradebookJobResponse":
        """Parse the export-start response, converting Canvas's string ids to ints."""
        return cls(
            attachment_id=int(data["attachment_id"]),
            progress_id=int(data["progress_id"]),
            filename=data["filename"],
        )


@dataclass
class Progress:
    """Canvas Progress object. Maps to GET /api/v1/progress/:id"""

    id: int
    workflow_state: ProgressState
    completion: float          # 0-100
    message: Optional[str] = None
    results: Optional[dict] = None

    @classmethod
    def from_api(cls, data: dict) -> "Progress":
        """Parse a Canvas Progress payload, defaulting a missing state to queued and a null completion to 0."""
        return cls(
            id=int(data["id"]),
            workflow_state=ProgressState(data.get("workflow_state", "queued")),
            completion=float(data.get("completion") or 0),
            message=data.get("message"),
            results=data.get("results"),
        )

    @property
    def is_terminal(self) -> bool:
        """True if this Progress has reached a final state (completed or failed) and polling should stop."""
        return self.workflow_state in (ProgressState.COMPLETED, ProgressState.FAILED)

    @property
    def succeeded(self) -> bool:
        """True if this Progress finished successfully (workflow_state == completed)."""
        return self.workflow_state == ProgressState.COMPLETED


@dataclass
class GradebookExport:
    """The final result of the export pipeline for one course."""

    course: Course
    job: GradebookJobResponse
    csv_bytes: bytes
    output_path: Optional[str] = None
