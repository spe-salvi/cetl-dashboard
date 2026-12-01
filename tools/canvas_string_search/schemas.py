"""Pydantic request/response models for the canvas_string_search router."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from tools.canvas_string_search.models import SearchType


class SearchRequest(BaseModel):
    """Body of POST /api/canvas_string_search: which courses to search and for what."""

    account_id: int | None = Field(
        None, description="Account to resolve SIS IDs against. Defaults to CANVAS_ACCOUNT_ID.",
    )
    course_sis_ids: list[str] = Field(
        ..., min_length=1, description="One or more course SIS IDs to search.",
    )
    search_type: SearchType = Field(
        SearchType.STRING,
        description="'string' searches search_string; 'library' searches every "
                     "configured library-link fragment and aggregates results.",
    )
    search_string: str = Field(
        "", description="Text to search for. Required (non-empty) when search_type is 'string'.",
    )
    concurrency: int = Field(20, ge=1, le=20, description="Concurrent course searches.")

    @model_validator(mode="after")
    def _search_string_required_in_string_mode(self) -> "SearchRequest":
        """Reject a blank search_string in string mode (FastAPI turns this into a 422)."""
        if self.search_type is SearchType.STRING and not self.search_string.strip():
            raise ValueError("search_string is required when search_type is 'string'.")
        return self


class JobCreated(BaseModel):
    """Response to a successful POST: the id used for the stream, rows and download URLs."""

    job_id: str


class MatchRowResponse(BaseModel):
    """One matching item as returned by GET /{job_id}/rows."""

    course_sis_id: str
    course_id: int
    item_name: str
    item_type: str
    item_url: str
    search_term: str
    string_in: str
    num_appears: int
