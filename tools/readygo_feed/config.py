"""
Tool-local settings for readygo_feed.

Runs always use live Canvas through the shared client. Two tool-specific
env vars, each request-overridable:
- READYGO_SEARCH_TERM: course-code substring filter applied at the API
  level (default "-OL-", matching the reference's CANVAS_SEARCH_TERM).
- READYGO_DEFAULT_TERM: optional fallback term ID when the request omits
  one (matching the reference's CANVAS_TERM), so a term doesn't have to
  be entered every run if it rarely changes within a semester.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_SEARCH_TERM = "-OL-"


class ReadyGoSettings(Settings):
    """Shared settings plus readygo_feed's own env vars, read lazily on access."""

    @property
    def search_term(self) -> str:
        """Default course search term (READYGO_SEARCH_TERM, else "-OL-")."""
        return os.environ.get("READYGO_SEARCH_TERM") or DEFAULT_SEARCH_TERM

    @property
    def default_term(self) -> int | None:
        """Fallback term ID (READYGO_DEFAULT_TERM), or None if unset or not a number."""
        raw = os.environ.get("READYGO_DEFAULT_TERM")
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None


settings = ReadyGoSettings()
