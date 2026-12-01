"""
Tool-local settings for teacher_activity_report.

The Canvas web session for scraping comes from an automatic login (see
``elearning_shared.web_login``), not from pasted or ``.env`` cookies.

Beta-URL variable names intentionally match the shared CANVAS_ENV
naming convention (`CANVAS_BASE_URL_BETA`/`CANVAS_TOKEN_BETA`) rather
than being tool-prefixed — these directly
extend the shared Canvas-credential namespace (a stable-token beta
instance is a property of the Canvas deployment, not of this tool), and
reusing the existing names means an existing `.env` carries over
unchanged. This tool does NOT use the shared `CANVAS_ENV` static-switch
machinery, though: `CANVAS_ENV` picks one tier for the whole process at
startup, while this tool needs a per-request live/beta choice (a form
field/CLI flag), which is a different kind of selection entirely.

Tuning knobs that are genuinely specific to this tool's pipeline shape
(thread pool sizes, the online-section marker) are prefixed `TAR_` to
avoid any ambiguity with other tools' env vars.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings, require_env

DEFAULT_SEARCH_TERM = "-OL-"
DEFAULT_MAX_WORKERS = 20
DEFAULT_COMMENT_WORKERS = 5


class TeacherActivitySettings(Settings):
    """Shared Canvas settings plus this tool's beta credentials and TAR_* tuning knobs, read from the environment on each access."""

    @property
    def canvas_base_url_beta(self) -> str:
        """Canvas beta instance URL, for a per-request 'beta' env selection. Required only when a run actually asks for beta."""
        return require_env("CANVAS_BASE_URL_BETA").rstrip("/")

    @property
    def canvas_token_beta(self) -> str:
        """Canvas beta instance API token. Required only when a run actually asks for beta."""
        return require_env("CANVAS_TOKEN_BETA")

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
