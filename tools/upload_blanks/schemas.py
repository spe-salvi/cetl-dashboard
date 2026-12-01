"""Shapes of the JSON the upload_blanks API accepts and returns (bad input becomes a 422)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TermOut(BaseModel):
    """One term in the dropdown; ``current`` marks the one in progress today."""

    id: int
    name: str
    sis_term_id: str | None = None
    start_at: str | None = None
    current: bool = False


class CourseOut(BaseModel):
    """One course in the course picker."""

    id: int
    name: str | None = None
    sis_course_id: str | None = None
    course_code: str | None = None
    workflow_state: str | None = None
    term: str | None = None
    term_start: str | None = None
    total_students: int | None = None


class AssignmentOut(BaseModel):
    """One assignment in the picker; ``uploadable`` is False when it can't take a PDF."""

    id: int
    name: str | None = None
    due_at: str | None = None
    published: bool | None = None
    html_url: str | None = None
    uploadable: bool
    problem: str | None = None


class StudentOut(BaseModel):
    """One student, as shown in the omit picker, the preview and the results."""

    id: int
    name: str | None = None
    sortable_name: str | None = None
    sis_user_id: str | None = None
    login_id: str | None = None


class CourseSearchOut(BaseModel):
    """A course search: ``match`` when the query clearly picked one, else ranked ``options``."""

    match: CourseOut | None = None
    options: list[CourseOut]


class AssignmentSearchOut(BaseModel):
    """An assignment search result."""

    match: AssignmentOut | None = None
    options: list[AssignmentOut]


class StudentSearchOut(BaseModel):
    """A student search result."""

    match: StudentOut | None = None
    options: list[StudentOut]


class PreviewRequest(BaseModel):
    """Which assignment to plan for, and which students to leave out."""

    course_id: int = Field(..., gt=0)
    assignment_id: int = Field(..., gt=0)
    omit_ids: list[int] = Field(default_factory=list, description="Canvas user IDs to skip.")


class PlanAssignmentOut(BaseModel):
    """The assignment the preview is for."""

    id: int
    name: str | None = None
    html_url: str | None = None


class PreviewOut(BaseModel):
    """Who would get a blank, who already submitted, and who was omitted."""

    assignment: PlanAssignmentOut
    student_count: int
    targets: list[StudentOut]
    already_submitted: list[StudentOut]
    omitted: list[StudentOut]


class UploadRequest(PreviewRequest):
    """
    Start the upload. ``student_ids`` are the "will get a blank" students
    from the preview the user confirmed: only they can be uploaded for.
    """

    student_ids: list[int] = Field(..., min_length=1)


class JobCreated(BaseModel):
    """The reply to starting an upload: the new job's id."""

    job_id: str


class ResultRowOut(BaseModel):
    """One student's outcome: uploaded, failed or skipped."""

    student_id: int
    name: str | None = None
    sortable_name: str | None = None
    sis_user_id: str | None = None
    login_id: str | None = None
    status: str
    detail: str | None = None
    submitted_at: str | None = None
