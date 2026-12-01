"""Pydantic request/response models for the respondus_settings router."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    """Body for POST /api/respondus_settings."""

    term_ids: list[int] = Field(
        ..., min_length=1,
        description="Canvas term IDs to audit. At least one is required — "
                     "this tool makes ~7 API calls per course, so an "
                     "accidental all-terms run is expensive to undo.",
    )
    concurrency: int = Field(20, ge=1, le=50, description="Concurrent course checks.")


class JobCreated(BaseModel):
    """Response to POST: the id used for every later call about this job."""

    job_id: str


class ErrorRowResponse(BaseModel):
    """One Errors-sheet row: a course and the rule violations found in it."""

    sis_course_id: str
    course_name: str
    errors: list[str]


class ItemRowResponse(BaseModel):
    """One Items-sheet row: a standardized item and its module/publication state."""

    sis_course_id: str
    item_name: str
    in_mod: bool
    mod_pub: bool
    item_pub: bool
    exists: bool
    item_type: str


class SummaryRowResponse(BaseModel):
    """One Course Summary row, as returned by GET /{job_id}/rows."""

    sis_course_id: str
    course_name: str
    any_present: bool
    tab_enabled: bool
    has_page: bool
    has_file: bool
    has_link: bool
    has_classic_quiz: bool
    has_new_quiz: bool
