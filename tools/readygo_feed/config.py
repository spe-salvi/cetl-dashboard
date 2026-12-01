"""
Tool-local settings for readygo_feed.

Reuses the CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA naming convention
CANVAS_ENV would use for its beta tier, WITHOUT CANVAS_ENV's static
per-process switch — same reasoning and pattern as teacher_activity_report,
tii_clarity_courses, and ms_lti_report: a per-request live/beta choice (a
form field), read directly via require_env().

Three tool-specific env vars beyond that, both request-overridable:
- READYGO_SEARCH_TERM: course-code substring filter applied at the API
  level (default "-OL-", matching the reference's CANVAS_SEARCH_TERM).
- READYGO_SEMESTER_TYPE: default segment profile ("fa-sp" or "summer").
- READYGO_DEFAULT_TERM: optional fallback term ID when the request omits
  one (matching the reference's CANVAS_TERM), so a term doesn't have to
  be entered every run if it rarely changes within a semester.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings, require_env

DEFAULT_SEARCH_TERM = "-OL-"
DEFAULT_SEMESTER_TYPE = "fa-sp"


class ReadyGoSettings(Settings):
    """Shared settings plus readygo_feed's own env vars, read lazily on access."""

    @property
    def canvas_base_url_beta(self) -> str:
        """Beta Canvas base URL (CANVAS_BASE_URL_BETA); raises ConfigError if unset."""
        return require_env("CANVAS_BASE_URL_BETA").rstrip("/")

    @property
    def canvas_token_beta(self) -> str:
        """Beta Canvas API token (CANVAS_TOKEN_BETA); raises ConfigError if unset."""
        return require_env("CANVAS_TOKEN_BETA")

    @property
    def search_term(self) -> str:
        """Default course search term (READYGO_SEARCH_TERM, else "-OL-")."""
        return os.environ.get("READYGO_SEARCH_TERM") or DEFAULT_SEARCH_TERM

    @property
    def semester_type(self) -> str:
        """Default segment profile; anything other than fa-sp/summer falls back to fa-sp."""
        value = os.environ.get("READYGO_SEMESTER_TYPE")
        return value if value in {"fa-sp", "summer"} else DEFAULT_SEMESTER_TYPE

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
