"""Pydantic request/response models for tii_clarity_courses routes (the wire format)."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class TiiClarityRequest(BaseModel):
    """Body of POST /api/tii_clarity_courses; every field is optional and falls back to server config."""

    account_id: int | None = Field(default=None, ge=1)
    env: str = "live"
    terms: list[int] | None = None
    concurrency: int | None = Field(default=None, ge=1, le=50)

    @model_validator(mode="after")
    def _check_env(self) -> "TiiClarityRequest":
        """Reject any Canvas instance other than live or beta."""
        if self.env not in {"live", "beta"}:
            raise ValueError("env must be 'live' or 'beta'.")
        return self


class JobCreated(BaseModel):
    """Response to a started scan: the id used by every other endpoint."""

    job_id: str


class AssignmentRowResponse(BaseModel):
    """One Clarity assignment row; all optional because Canvas can send nulls (e.g. no SIS ID)."""

    assignment_id: int | None = None
    course_id: str | None = None
    assignment_name: str | None = None
    clarity_type: str | None = None
