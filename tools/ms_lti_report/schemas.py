"""Pydantic request/response models for ms_lti_report routes."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class MsLtiRequest(BaseModel):
    """Body of `POST /api/ms_lti_report`: which term to scan, on which Canvas, and how many courses at once."""

    account_id: int | None = None
    env: str = "live"
    term_id: int
    concurrency: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def _check_env(self) -> "MsLtiRequest":
        """Reject any `env` other than live or beta, so a typo can't silently hit the wrong Canvas."""
        if self.env not in {"live", "beta"}:
            raise ValueError("env must be 'live' or 'beta'.")
        return self


class JobCreated(BaseModel):
    """Response to a successful POST: the id used for the stream/rows/download URLs."""

    job_id: str


class MsLtiRowResponse(BaseModel):
    """One result row: a course's SIS ID and one Microsoft type detected in it."""

    course_id: str | None = None
    type_name: str | None = None
