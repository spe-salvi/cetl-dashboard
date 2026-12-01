"""Pydantic request/response models for the gradebook_export router."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class StartRunIn(BaseModel):
    """The POST body that starts a run: an optional term and stop-on-error override, plus the required archive password."""

    term_id: Optional[int] = None          # overrides ENROLLMENT_TERM_ID for this run
    stop_on_error: Optional[bool] = None    # overrides STOP_ON_ERROR for this run
    # Encrypts the output archive. Never logged, stored, or echoed back.
    archive_password: str = Field(min_length=1)


class JobCreated(BaseModel):
    """The 202 response to POST: the new job's id, used for every follow-up request."""

    job_id: str


class CourseResultOut(BaseModel):
    """One row of GET /{job_id}/courses: a course and whether its gradebook exported."""

    course_id: int
    course_code: str
    course_name: str
    succeeded: bool
    error: Optional[str] = None
