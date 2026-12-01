"""
Tool-local settings for tii_clarity_courses.

Two env vars beyond the shared Settings base:

- ``TII_TERMS`` — comma-separated Canvas enrollment term IDs to scan.
  Defaults to the hardcoded 17-term list below (the reference tool's
  14 terms plus 121-123) so an unset env var still does something
  reasonable. Editable without a redeploy, per explicit user approval —
  the reference tool required editing a Python file to add a new term
  each academic cycle.
- ``TII_MAX_WORKERS`` — bounded concurrency for scanning courses'
  assignments. Defaults to 20, matching the reference's own MAX_WORKERS.

The reference tool's comments labelled both 120 and 118 "Summer 2025";
both labels were wrong. Confirmed by CETL staff (2026-11-13): 120 is
Fall 2024, 118 is Summer 2026 and 115 is Summer 2025. Canvas term IDs are
not in date order (Fall 2024 = 120, Spring 2025 = 114), so never infer a
term from its ID; the dashboard's term picker shows Canvas's own names.

Also reuses the CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA naming convention
CANVAS_ENV would use for its beta tier, WITHOUT using CANVAS_ENV's static
per-process switch machinery — this tool needs a per-request live/beta
choice (a form field), matching teacher_activity_report's precedent.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings, require_env

# The reference's config/term_config.py TERMS list (120 down to 107), plus
# Fall 2026 (121), Spring 2027 (122) and Summer 2027 (123), added 2026-11-13.
# Add each new term here (or in TII_TERMS) as Canvas creates it.
DEFAULT_TERMS: tuple[int, ...] = (
    123, 122, 121,
    120, 119, 118, 117, 116, 115, 114, 113, 112, 111, 110, 109, 108, 107,
)
DEFAULT_MAX_WORKERS = 20


class TiiClaritySettings(Settings):
    """Shared Canvas settings plus this tool's beta credentials, term list and worker count."""

    @property
    def canvas_base_url_beta(self) -> str:
        """Beta Canvas base URL (no trailing slash); raises ConfigError when unset."""
        return require_env("CANVAS_BASE_URL_BETA").rstrip("/")

    @property
    def canvas_token_beta(self) -> str:
        """API token for beta Canvas; raises ConfigError when unset."""
        return require_env("CANVAS_TOKEN_BETA")

    @property
    def terms(self) -> list[int]:
        """
        Enrollment term IDs to scan by default. Reads TII_TERMS as a
        comma-separated list; falls back to DEFAULT_TERMS when unset or
        empty (an empty env var is almost certainly a misconfiguration,
        not an intentional "scan nothing").
        """
        raw = os.environ.get("TII_TERMS")
        if not raw or not raw.strip():
            return list(DEFAULT_TERMS)
        try:
            return [int(t.strip()) for t in raw.split(",") if t.strip()]
        except ValueError:
            return list(DEFAULT_TERMS)

    @property
    def max_workers(self) -> int:
        """How many courses to scan at once (TII_MAX_WORKERS); bad or non-positive values fall back to 20."""
        raw = os.environ.get("TII_MAX_WORKERS")
        if not raw:
            return DEFAULT_MAX_WORKERS
        try:
            value = int(raw)
        except ValueError:
            return DEFAULT_MAX_WORKERS
        return value if value >= 1 else DEFAULT_MAX_WORKERS


settings = TiiClaritySettings()
