"""Pydantic request/response models for ms_lti_report routes."""

from __future__ import annotations

from pydantic import BaseModel


class MsLtiRequest(BaseModel):
    """Body of `POST /api/ms_lti_report`: which term to scan (always on live Canvas)."""

    account_id: int | None = None
    term_id: int


class JobCreated(BaseModel):
    """Response to a successful POST: the id used for the stream/rows/download URLs."""

    job_id: str


class MsLtiRowResponse(BaseModel):
    """One result row: a course's SIS ID and one Microsoft type detected in it."""

    course_id: str | None = None
    type_name: str | None = None
