"""Pydantic request/response models for the teacher_activity_report router."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TeacherActivityRequest(BaseModel):
    """Body of POST /api/teacher_activity_report: which term to report on, plus optional overrides."""

    account_id: int | None = Field(
        None, description="Account to scan. Defaults to CANVAS_ACCOUNT_ID if omitted.",
    )
    term_id: int = Field(..., description="Canvas enrollment term id.")
    search_term: str | None = Field(
        None, description="SIS-course-id substring marking a section as online. Defaults to TAR_SEARCH_TERM / '-OL-'.",
    )


class JobCreated(BaseModel):
    """Response to a successful start: the id used for every later call about this run."""

    job_id: str


# Report rows are returned as plain dicts, not a strict schema: the
# scraped columns ("Current Score", "Ungraded Assignments", ...) come
# back as whatever text Canvas's HTML table rendered (not always a clean
# number — e.g. an unsubmitted assignment can render blank), and their
# keys are CSV-style headers with spaces, matching the reference tool's
# own output columns one-for-one.
