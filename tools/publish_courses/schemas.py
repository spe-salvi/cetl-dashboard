"""Shapes of the JSON the publish_courses API accepts and returns.

FastAPI uses these to validate requests (bad input becomes a 422). Internal types live in models.py.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator, model_validator

from tools.publish_courses.models import Action, Modality


class PublishRequest(BaseModel):
    """What the form sends to start a run: which term, publish or unpublish, and which sections."""

    account_id: int | None = Field(
        None, description="Account to scan. Defaults to CANVAS_ACCOUNT_ID if omitted.",
    )
    term_id: int | None = Field(None, description="Canvas enrollment term id.")
    term_name: str | None = Field(
        None, description="Canvas enrollment term name (exact match). Provide exactly "
                           "one of term_id/term_name.",
    )
    action: Action = Field(..., description="publish or unpublish.")
    modality: Modality = Field(
        Modality.ALL, description="Restrict to online or on-ground sections, or all.",
    )
    dry_run: bool = Field(
        True, description="Preview what would happen without calling the Canvas API. "
                          "On unless the request turns it off, like every tool that changes Canvas. "
                            "The preview result is downloadable exactly like a real run.",
    )
    online_sis_pattern: str | None = Field(
        None, description="Regex matched against sis_course_id to classify a course as "
                           "online. Defaults to the '-OL-' token convention.",
    )

    @field_validator("online_sis_pattern")
    @classmethod
    def _pattern_must_compile(cls, v: str | None) -> str | None:
        """Rejects a regex that won't compile, so the user gets a 422 now instead of a failed job later."""
        if v:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"online_sis_pattern is not a valid regex: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _exactly_one_term_selector(self) -> "PublishRequest":
        """Makes sure the caller picked a term by id or by name, but not both."""
        if bool(self.term_id) == bool(self.term_name):
            raise ValueError("Provide exactly one of term_id or term_name.")
        return self


class JobCreated(BaseModel):
    """The reply to starting a run: just the new job's id."""

    job_id: str


class TermResponse(BaseModel):
    """One enrollment term, as listed in the form's term dropdown."""

    id: int
    name: str
    start_at: str | None = None
    end_at: str | None = None


class CourseOutcomeResponse(BaseModel):
    """One course's result row, as returned by the /rows endpoint."""

    course_id: int
    sis_course_id: str
    name: str
    previous_state: str
    action: str
    status: str
    detail: str
    timestamp: str
