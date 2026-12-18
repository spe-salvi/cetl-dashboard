"""Request/response schemas for readygo_feed (the HTTP wire format only)."""

from __future__ import annotations

from pydantic import BaseModel


class ReadyGoRequest(BaseModel):
    """Body of POST /api/readygo_feed; blank fields fall back to configured defaults."""

    account_id: int | None = None
    term_id: int | None = None
    search_term: str | None = None


class JobCreated(BaseModel):
    """Response to a successful POST: the new job's id."""

    job_id: str


class SegmentSummary(BaseModel):
    """One segment's label, course count and changes since the last run of its term, without its rows."""

    label: str
    count: int
    added: int | None = None    # None: no earlier run of this term to compare with
    removed: int | None = None


class ToolConfig(BaseModel):
    """Shape of GET /config (documented here; the route returns a plain dict)."""

    default_term: int | None
    default_search_term: str
