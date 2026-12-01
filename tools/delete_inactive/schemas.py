"""Pydantic request/response models for the delete_inactive router (the HTTP wire format)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class DeleteInactiveRequest(BaseModel):
    """Body of POST /api/delete_inactive: which term to clean up, and whether to really delete."""

    term_key: str = Field(..., description="A key from TERM_DEFINITIONS — see GET /terms.")
    dry_run: bool = Field(
        True, description="Fetch, filter, and report without deleting anything. "
                           "The Canvas environment (live/beta/test) is fixed for the "
                           "whole dashboard process via CANVAS_ENV, not chosen per request.",
    )
    cutoff: str | None = Field(
        None, description="Optional ISO 8601 date/datetime (e.g. '2026-05-12' or "
                           "'2026-05-12T17:00:00-04:00'). When set, only inactive "
                           "enrollments whose updated_at is before this cutoff are "
                           "targeted — a narrower 'catch-up' run alongside the ordinary "
                           "one. Bare inputs with no UTC offset are treated as "
                           "America/New_York. Omit for an ordinary run.",
    )
    concurrency: int = Field(20, ge=1, le=50, description="Concurrent enrollment fetches/deletions.")


class JobCreated(BaseModel):
    """Response to a successful POST: the id used to stream, poll, and download the run."""

    job_id: str


class TermOut(BaseModel):
    """One entry in GET /terms — a term key the user can pick in the dropdown."""

    key: str
    label: str
    include_orgs: bool


class EnrollmentRowResponse(BaseModel):
    """One targeted enrollment in GET /{job_id}/rows, with its outcome in ``status``."""

    course_id: int
    sis_course_id: str
    course_name: str
    enrollment_id: int
    user_id: int
    sis_user_id: str
    sis_section_id: str
    role: str
    status: str
    detail: str
    timestamp: str
