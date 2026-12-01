"""Pydantic request/response models for the ol_student_activity router."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class ActivityReportRequest(BaseModel):
    """Body of ``POST /api/ol_student_activity`` — which term/level to report on, plus tuning knobs."""

    account_id: int | None = Field(
        None, description="Account to scan. Defaults to CANVAS_ACCOUNT_ID if omitted.",
    )
    term_id: int | None = Field(None, description="Canvas enrollment term id.")
    term_name: str | None = Field(
        None, description="Canvas enrollment term name (exact match). Provide exactly "
                           "one of term_id/term_name.",
    )
    level: str = Field(
        "both", description="Which academic level(s) to report on: 'undergrad', 'grad', or 'both'.",
    )
    search_term: str | None = Field(
        None, description="SIS-course-id substring marking a section as online. "
                           "Defaults to OL_ACTIVITY_SEARCH_TERM / '-OL-'.",
    )
    failing_threshold: float | None = Field(
        None, ge=0, le=100, description="Score below which a student is flagged failing. "
                                         "Defaults to OL_ACTIVITY_FAILING_THRESHOLD / 60.0.",
    )
    concurrency: int = Field(20, ge=1, le=50, description="Concurrent course fetches (enrollments, assignments, analytics, students, activity).")
    submission_concurrency: int = Field(
        5, ge=1, le=20, description="Concurrent submissions-endpoint fetches — kept tighter than "
                                     "concurrency since that endpoint is the heaviest and most 429-prone.",
    )

    @model_validator(mode="after")
    def _validate(self) -> "ActivityReportRequest":
        """Require exactly one of term_id/term_name and a known level; failures become a 422."""
        if bool(self.term_id) == bool(self.term_name):
            raise ValueError("Provide exactly one of term_id or term_name.")
        if self.level not in {"undergrad", "grad", "both"}:
            raise ValueError("level must be 'undergrad', 'grad', or 'both'.")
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


class ActivityRowResponse(BaseModel):
    """One report row (one student in one course) as returned by ``GET /{job_id}/rows``."""

    sortable_name: str
    sis_user_id: str | None = None
    email: str | None = None
    sis_course_id: str
    course_name: str
    current_score: float
    failing: bool
    missing: int
    late: int
    page_views: int
    participations: int
    last_pageview: str | None = None
    last_participation: str | None = None
    level: str
