"""Pydantic request/response models for the download_course_content API."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class StartRunIn(BaseModel):
    """Body of ``POST /api/download_course_content``. Leave ``term_id`` out to use CANVAS_TERM_ID."""

    term_id: Optional[int] = None   # overrides CANVAS_TERM_ID (if set) for this run


class JobCreated(BaseModel):
    """Response to starting a run: the id to stream, poll, download or cancel with."""

    job_id: str


class CourseResultOut(BaseModel):
    """One row of ``GET /{job_id}/courses``: whether a course exported, and why not if it didn't."""

    course_id: int
    course_code: str
    course_name: str
    succeeded: bool
    error: Optional[str] = None
