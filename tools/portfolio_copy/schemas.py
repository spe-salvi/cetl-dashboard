"""
Pydantic request/response models for the portfolio_copy API.

A single job-driven flow (unlike portfolio_provisioning's two flows):
``POST /api/portfolio_copy`` submits a background job (JobRegistry/SSE,
same shape as every other tool in this monorepo), since even a
dry-run scan of every course in a sub-account can take a while.

Ported from the reference's ``api/schemas.py``. Runs always target live
Canvas, so there is no ``env`` field.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class StartRunIn(BaseModel):
    """Body of POST /api/portfolio_copy. dry_run defaults to True so a bare request never writes to Canvas."""

    profile: str  # "faculty_awards" | "tenure_promotion"
    dry_run: bool = True
    emails: Optional[list[str]] = None  # required for search-mode profiles
    # Sub-account the copies are created in; blank = the profile's default.
    dest_account_id: Optional[int] = Field(default=None, gt=0)
    # New course-code prefix (e.g. "FA26-"); blank = the profile's default.
    # Only for profiles with a default_code_prefix (Faculty Awards).
    # Letters, digits, '-', '_' and '.', up to 20 characters.
    code_prefix: Optional[str] = Field(
        default=None, min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_.\-]+$",
    )
    # Profiles with supports_overwrite only (Tenure & Promotion): delete old
    # destination courses whose code matches a new copy, after it succeeds.
    overwrite: bool = False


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
    # Overwrite runs: old courses deleted (dry run: that would be deleted).
    deleted_ids: list[int] = []


class ProfileOut(BaseModel):
    """One entry of GET /profiles, used to build the form's profile picker."""

    key: str
    label: str
    source_mode: str  # "sub_accounts" | "search"
    dest_sub_account_id: int  # default destination; the form pre-fills it
    # Default new-course-code prefix; null = the profile takes no prefix
    # override, so the form hides the prefix toggle.
    default_code_prefix: Optional[str] = None
    code_suffix: str = ""  # added after every new code, e.g. "-R"
    supports_overwrite: bool = False  # shows the form's Overwrite checkbox
