"""
Tool-local settings for download_course_content.

Follows the same "tool-scoped Settings subclass" pattern as
``portfolio_copy/config.py``. ``CANVAS_ENV`` is static/process-wide
here (see ``elearning_shared.config.Settings``) — like
``delete_inactive``/``publish_courses``/``portfolio_provisioning``,
this tool has no genuine per-request need to target a different Canvas
tier; a run just reads whatever term the process's configured Canvas
instance has and downloads it. The only per-request field is an
optional ``term_id`` override (see ``schemas.StartRunIn``).

``zip_password`` is treated as sensitive like a credential — env-var
only, never logged, never returned from any API response — even
though it's a tool-local operational setting rather than a Canvas
token, because it protects the exported course content itself.
"""

from __future__ import annotations

import os
from pathlib import Path

from elearning_shared.config import Settings, require_env


def _int_env(key: str, default: int) -> int:
    """Read an integer env var, falling back to ``default`` when it is unset or not a number."""
    raw = os.environ.get(key)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float_env(key: str, default: float) -> float:
    """Read a decimal env var, falling back to ``default`` when it is unset or not a number."""
    raw = os.environ.get(key)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


class DownloadCourseContentSettings(Settings):
    """Shared dashboard settings plus this tool's own env vars. Each property re-reads the environment when accessed."""

    @property
    def zip_password(self) -> str:
        """Password for the AES-256 output archive. Required — never logged or returned in an API response."""
        return require_env("ZIP_PASSWORD")

    @property
    def default_term_id(self) -> int | None:
        """
        The term used when a run's request body doesn't override
        ``term_id``. Optional here (unlike the reference's required
        ``CANVAS_TERM_ID``) since the web tool can just require the
        field on every request instead — but if it's set, it's used as
        a convenient default. Returns None if unset.
        """
        raw = os.environ.get("CANVAS_TERM_ID")
        return int(raw) if raw else None

    @property
    def output_zip_filename(self) -> str:
        """Filename (not path — each job writes into its own temp dir) for the output archive. Any folder part of OUTPUT_ZIP is dropped."""
        return Path(os.environ.get("OUTPUT_ZIP", "")).name or "canvas_course_backups.zip"

    @property
    def export_concurrency(self) -> int:
        """How many Canvas content exports may be in flight at once (EXPORT_CONCURRENCY, default 20)."""
        return _int_env("EXPORT_CONCURRENCY", 20)

    @property
    def download_concurrency(self) -> int:
        """How many finished exports may be downloading at once (DOWNLOAD_CONCURRENCY, default 20)."""
        return _int_env("DOWNLOAD_CONCURRENCY", 20)

    @property
    def poll_interval(self) -> float:
        """Seconds between checks on a course export's progress (POLL_INTERVAL, default 2)."""
        return _float_env("POLL_INTERVAL", 2.0)

    @property
    def export_timeout_seconds(self) -> float:
        """How long one course's export may run before it is marked failed (EXPORT_TIMEOUT_SECONDS, default 1800)."""
        return _float_env("EXPORT_TIMEOUT_SECONDS", 1800.0)


settings = DownloadCourseContentSettings()
