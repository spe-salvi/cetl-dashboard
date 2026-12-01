"""Pydantic request/response models for the canvas_tab_auditor router."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    """Body for POST /api/canvas_tab_auditor."""

    tool_name: str = Field(..., min_length=1, description="Exact tab/tool label to search for, e.g. 'LockDown Browser'.")
    term_ids: list[int] = Field(..., min_length=1, description="Canvas enrollment term IDs to audit (at least one).")
    concurrency: int = Field(20, ge=1, le=100, description="Concurrent tab-check requests.")


class JobCreated(BaseModel):
    """Response to POST: the ID the browser uses to follow and fetch the job."""

    job_id: str


class AuditRowResponse(BaseModel):
    """One course's line in GET /{job_id}/rows; status is "Yes", "No", or "Error"."""

    course_id: int
    sis_id: str
    course_code: str
    course_name: str
    status: str
    error: str | None = None
