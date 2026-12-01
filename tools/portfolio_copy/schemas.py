"""
Pydantic request/response models for the portfolio_copy API.

A single job-driven flow (unlike portfolio_provisioning's two flows):
``POST /api/portfolio_copy`` submits a background job (JobRegistry/SSE,
same shape as every other tool in this monorepo), since even a
dry-run scan of every course in a sub-account can take a while.

Ported from the reference's ``api/schemas.py``. ``env`` is kept as a
genuine per-request field (unlike delete_inactive/publish_courses/
portfolio_provisioning's static, process-wide CANVAS_ENV) — see
config.py's module docstring.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, model_validator


class StartRunIn(BaseModel):
    """Body of POST /api/portfolio_copy. dry_run defaults to True so a bare request never writes to Canvas."""

    profile: str  # "faculty_awards" | "tenure_promotion"
    dry_run: bool = True
    env: str = "live"  # "live" | "beta" | "test"
    emails: Optional[list[str]] = None  # required for search-mode profiles
    # Sub-account the copies are created in; blank = the profile's default.
    dest_account_id: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _check_env(self) -> "StartRunIn":
        """Reject any env other than live, beta or test (FastAPI turns this into a 422)."""
        if self.env not in ("live", "beta", "test"):
            raise ValueError("env must be 'live', 'beta', or 'test'")
        return self


class JobCreated(BaseModel):
    """Response of POST: the id used for every later status, stream and download call."""

    job_id: str


class CopyResultOut(BaseModel):
    """One row of GET /{job_id}/rows. Everything but success is optional because not-found and dry-run rows leave fields empty."""

    source_id: Optional[int] = None
    source_code: Optional[str] = None
    dest_id: Optional[int] = None
    success: bool
    error: Optional[str] = None
    email: Optional[str] = None
    username: Optional[str] = None


class ProfileOut(BaseModel):
    """One entry of GET /profiles, used to build the form's profile picker."""

    key: str
    label: str
    source_mode: str  # "sub_accounts" | "search"
    dest_sub_account_id: int  # default destination; the form pre-fills it
