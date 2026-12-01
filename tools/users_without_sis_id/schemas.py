"""Pydantic request/response models for the users_without_sis_id router."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    """Body of POST /api/users_without_sis_id; every field is optional."""

    account_id: int | None = Field(
        None, ge=1, description="Account to scan. Defaults to CANVAS_ACCOUNT_ID if omitted.",
    )
    verify_logins: bool = Field(
        True,
        description="Double-check each candidate against the Logins API for an "
                     "SIS ID on a secondary pseudonym the account-level list misses. "
                     "Slower (one extra call per candidate) but more thorough.",
    )
    concurrency: int = Field(20, ge=1, le=50, description="Concurrent login lookups when verify_logins is set.")


class JobCreated(BaseModel):
    """Reply to a successful POST: the id used for the stream, rows, and download endpoints."""

    job_id: str


class UserRowResponse(BaseModel):
    """One row of GET /{job_id}/rows. UserRecord.from_api turns Canvas nulls into empty strings, so every field is always set."""

    id: int
    name: str
    sortable_name: str
    login_id: str
    email: str
    created_at: str
    last_login: str
