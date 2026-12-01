"""
Tool-local settings for ms_lti_report.

One env var beyond the shared Settings base: ``MS_LTI_MAX_WORKERS``,
bounded concurrency for scanning courses (tabs + module items +
assignments, all three checked per course). Defaults to 20 (the
dashboard-wide default; the reference used 50).

Reuses the CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA naming convention
CANVAS_ENV would use for its beta tier, WITHOUT using CANVAS_ENV's static
per-process switch machinery — same reasoning as teacher_activity_report
and tii_clarity_courses: a per-request live/beta choice (a form field).
The reference tool defined BETA_URL/BETA_API_URL in its own config.py but
never actually used them anywhere in controller.py or the api/ modules —
beta support was dead code there. Wired up for real here, per explicit
user approval.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings, require_env

DEFAULT_MAX_WORKERS = 20


class MsLtiSettings(Settings):
    """Shared settings plus this tool's beta-Canvas credentials and worker count."""

    @property
    def canvas_base_url_beta(self) -> str:
        """Beta Canvas base URL (`CANVAS_BASE_URL_BETA`), trailing slash removed; raises ConfigError if unset."""
        return require_env("CANVAS_BASE_URL_BETA").rstrip("/")

    @property
    def canvas_token_beta(self) -> str:
        """Beta Canvas API token (`CANVAS_TOKEN_BETA`); raises ConfigError if unset."""
        return require_env("CANVAS_TOKEN_BETA")

    @property
    def max_workers(self) -> int:
        """How many courses to scan at once (`MS_LTI_MAX_WORKERS`); falls back to 20 when unset, non-numeric, or below 1."""
        raw = os.environ.get("MS_LTI_MAX_WORKERS")
        if not raw:
            return DEFAULT_MAX_WORKERS
        try:
            value = int(raw)
        except ValueError:
            return DEFAULT_MAX_WORKERS
        return value if value >= 1 else DEFAULT_MAX_WORKERS


settings = MsLtiSettings()
