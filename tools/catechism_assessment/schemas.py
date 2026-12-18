"""Pydantic request/response models for the catechism_assessment router."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ExamWindow(BaseModel):
    """When one exam opens (12:00 AM) and closes (due and until, 11:59 PM), Eastern time."""

    open: date
    close: date

    @model_validator(mode="after")
    def _open_before_close(self) -> "ExamWindow":
        """An exam can't close before it opens."""
        if self.close < self.open:
            raise ValueError(f"closes ({self.close}) before it opens ({self.open})")
        return self


class CampusDates(BaseModel):
    """Both exams' dates for one campus."""

    exam1: ExamWindow
    exam2: ExamWindow

    @model_validator(mode="after")
    def _exam1_first(self) -> "CampusDates":
        """Exam 2 is the end-of-semester exam, so it opens after Exam 1 closes."""
        if self.exam2.open <= self.exam1.close:
            raise ValueError("Exam 2 must open after Exam 1 closes")
        return self


class ExamDates(BaseModel):
    """The dates entered on the form: Main campus & online, and Gaming, Austria."""

    main: CampusDates
    gaming: CampusDates


class ReviewRequest(BaseModel):
    """Body for POST /api/catechism_assessment."""

    term_id: int = Field(..., gt=0, description="The Canvas term whose sections and exam dates are reviewed.")
    dates: ExamDates = Field(..., description="The open and close dates every exam should have, by campus.")
    instance: Literal["live", "beta", "test"] = Field(
        "live", description="The Canvas the run reads (and Apply changes): Live, Beta or Test.",
    )


class PlanRequest(ReviewRequest):
    """Body for POST /api/catechism_assessment/plan: a review request plus the courses to update."""

    courses: list[Literal["101", "110", "115"]] = Field(
        default_factory=lambda: ["101", "110", "115"], min_length=1,
        description="The courses whose blueprints and sections this run covers.",
    )


class ApplyRequest(BaseModel):
    """Body for POST /api/catechism_assessment/apply."""

    plan_job_id: str = Field(..., description="The finished Prepare job whose plan is applied.")
    choices: dict[int, int | None] = Field(
        default_factory=dict,
        description="Section course id -> blueprint course id (null to skip the section); "
                    "sections left out keep the plan's choice.",
    )


class JobCreated(BaseModel):
    """Response to POST: the id used for every later call about this job."""

    job_id: str


class ExamResponse(BaseModel):
    """One exam's dates and settings, as found in a blueprint or a section."""

    quiz_id: int | None = None
    title: str = ""
    unlock_at: str | None = None
    due_at: str | None = None
    lock_at: str | None = None
    unlock_at_local: str = ""
    due_at_local: str = ""
    lock_at_local: str = ""
    time_limit: int | None = None
    allowed_attempts: int | None = None
    question_count: int | None = None
    points_possible: float | None = None
    published: bool = False
    locked: bool = False
    from_blueprint: bool = False
    show_correct_answers: bool | None = None
    hide_results: str | None = None


class BlueprintRowResponse(BaseModel):
    """One Catechism blueprint and what needs fixing in it."""

    course_id: int
    name: str
    course_code: str
    course_number: str | None = None
    campus: str = "main"
    url: str
    last_sync_at: str | None = None
    last_sync_local: str = ""
    unsynced_changes: int = 0
    sections_this_term: int = 0
    other_term_associations: int = 0
    exam1: ExamResponse | None = None
    exam2: ExamResponse | None = None
    issues: list[str]
    error: str | None = None


class SectionRowResponse(BaseModel):
    """One THE-101/110/115 section and what needs cleaning up in it."""

    course_id: int
    name: str
    course_code: str
    sis_course_id: str
    course_number: str
    campus: str = "main"
    published: bool
    url: str
    blueprint: str = ""
    blueprint_id: int | None = None
    module_after: str = ""
    exam1: ExamResponse | None = None
    exam2: ExamResponse | None = None
    issues: list[str]
    error: str | None = None


class TermResponse(BaseModel):
    """The reviewed term."""

    id: int
    name: str
    start_at: str | None = None
    end_at: str | None = None


class InstanceInfo(BaseModel):
    """The Canvas a run used."""

    key: Literal["live", "beta", "test"] = "live"
    label: str = "Live"
    host: str | None = None


class RowsResponse(BaseModel):
    """GET /{job_id}/rows: both tables of a finished review."""

    term: TermResponse
    instance: InstanceInfo = Field(default_factory=InstanceInfo)
    dates: ExamDates | None = None
    blueprints: list[BlueprintRowResponse]
    sections: list[SectionRowResponse]
