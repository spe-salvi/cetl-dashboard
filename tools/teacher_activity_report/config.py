"""
Tool-local settings for teacher_activity_report.

The Canvas web session for scraping comes from an automatic login (see
``elearning_shared.web_login``), not from pasted or ``.env`` cookies.

Runs always use live Canvas (the shared CANVAS_BASE_URL/CANVAS_TOKEN):
the automatic login only works there.

Tuning knobs that are genuinely specific to this tool's pipeline shape
(thread pool sizes, the online-section marker) are prefixed `TAR_` to
avoid any ambiguity with other tools' env vars.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_SEARCH_TERM = "-OL-"
DEFAULT_MAX_WORKERS = 20
DEFAULT_COMMENT_WORKERS = 5


class TeacherActivitySettings(Settings):
    """Shared Canvas settings plus this tool's TAR_* tuning knobs, read from the environment on each access."""

    @property
    def search_term(self) -> str:
        """SIS-course-id substring marking a section as online. Falls back to '-OL-' when unset."""
        raw = os.environ.get("TAR_SEARCH_TERM")
        return raw.strip() if raw and raw.strip() else DEFAULT_SEARCH_TERM

    @property
    def max_workers(self) -> int:
        """Thread pool size for Canvas API calls and page scraping. Falls back to 20 when unset or invalid."""
        return self._int_env("TAR_MAX_WORKERS", DEFAULT_MAX_WORKERS)

    @property
    def comment_workers(self) -> int:
        """Separate, smaller thread pool for the heavy submissions+comments endpoint. Falls back to 5 when unset or invalid."""
        return self._int_env("TAR_COMMENT_WORKERS", DEFAULT_COMMENT_WORKERS)

    @staticmethod
    def _int_env(key: str, default: int) -> int:
        """Read an integer env var, using `default` when it is unset, blank, or not a number."""
        raw = os.environ.get(key)
        if not raw or not raw.strip():
            return default
        try:
            return int(raw)
        except ValueError:
            return default


settings = TeacherActivitySettings()
