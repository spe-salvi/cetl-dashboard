"""
Tool-local settings for ms_lti_report.

One env var beyond the shared Settings base: ``MS_LTI_MAX_WORKERS``,
bounded concurrency for scanning courses (tabs + module items +
assignments, all three checked per course). Defaults to 20 (the
dashboard-wide default; the reference used 50).
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_MAX_WORKERS = 20


class MsLtiSettings(Settings):
    """Shared settings plus this tool's worker count."""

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
