"""Pydantic request/response models for tii_clarity_courses routes (the wire format)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TiiClarityRequest(BaseModel):
    """Body of POST /api/tii_clarity_courses; every field is optional and falls back to server config."""

    account_id: int | None = Field(default=None, ge=1)
    terms: list[int] | None = None


class JobCreated(BaseModel):
    """Response to a started scan: the id used by every other endpoint."""

    job_id: str


class AssignmentRowResponse(BaseModel):
    """One Clarity assignment row; all optional because Canvas can send nulls (e.g. no SIS ID)."""

    assignment_id: int | None = None
    course_id: str | None = None
    assignment_name: str | None = None
    clarity_type: str | None = None
    course_url: str | None = None
    assignment_url: str | None = None
