"""Pydantic request/response models for the gk_student_activity router."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class GkActivityRequest(BaseModel):
    """Body of ``POST /api/gk_student_activity``: which term to report on, plus tuning knobs."""

    account_id: int | None = Field(
        None, description="Account to scan. Defaults to CANVAS_ACCOUNT_ID if omitted.",
    )
    term_id: int | None = Field(None, description="Canvas enrollment term id.")
    term_name: str | None = Field(
        None, description="Canvas enrollment term name (exact match). Provide exactly "
                           "one of term_id/term_name.",
    )
    search_term: str | None = Field(
        None, description="SIS-course-id substring marking a GK section. "
                           "Defaults to GK_ACTIVITY_SEARCH_TERM / '-GK'.",
    )
    concurrency: int = Field(20, ge=1, le=50, description="Concurrent Canvas requests (enrollments, student profiles).")

    @model_validator(mode="after")
    def _validate(self) -> "GkActivityRequest":
        """Require exactly one of term_id/term_name; a failure becomes a 422."""
        if bool(self.term_id) == bool(self.term_name):
            raise ValueError("Provide exactly one of term_id or term_name.")
        return self


class JobCreated(BaseModel):
    """Response to a started run: the job id to stream/poll."""

    job_id: str


class TermResponse(BaseModel):
    """One enrollment term for the frontend's term dropdown."""

    id: int
    name: str
    start_at: str | None = None
    end_at: str | None = None


class GkActivityRowResponse(BaseModel):
    """One report row (a student with no activity in one GK course) as returned by ``GET /{job_id}/rows``."""

    sortable_name: str
    sis_user_id: str | None = None
    email: str | None = None
    sis_course_id: str
    course_name: str
    mom_email: str = ""
    dad_email: str = ""
    guardian_email: str = ""


class ParentFileResponse(BaseModel):
    """The stored parent email file, as shown on the page."""

    filename: str
    size_bytes: int
    uploaded_at: str
    student_count: int
