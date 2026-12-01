"""Request/response schemas for readygo_feed (the HTTP wire format only)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, model_validator


class ReadyGoRequest(BaseModel):
    """Body of POST /api/readygo_feed; blank fields fall back to configured defaults."""

    account_id: int | None = None
    env: Literal["live", "beta"] = "live"
    term_id: int | None = None
    search_term: str | None = None
    semester_type: Literal["fa-sp", "summer"] | None = None

    @model_validator(mode="after")
    def _check_env(self) -> "ReadyGoRequest":
        """Reject any env other than live/beta (belt-and-braces with the Literal type)."""
        if self.env not in {"live", "beta"}:
            raise ValueError("env must be 'live' or 'beta'")
        return self


class JobCreated(BaseModel):
    """Response to a successful POST: the new job's id."""

    job_id: str


class SegmentSummary(BaseModel):
    """One segment's label and course count, without its rows."""

    label: str
    count: int


class ToolConfig(BaseModel):
    """Shape of GET /config (documented here; the route returns a plain dict)."""

    beta_configured: bool
    default_term: int | None
    default_search_term: str
    default_semester_type: str
