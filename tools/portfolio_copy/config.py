"""
Tool-local settings for portfolio_copy.

Runs always use live Canvas through the shared client; the only
tool-specific settings are the course-copy polling knobs.
"""

from __future__ import annotations

from elearning_shared.config import Settings


class PortfolioCopySettings(Settings):
    """Shared settings plus the copy-polling knobs this tool reads from the environment."""

    @property
    def copy_poll_interval(self) -> float:
        """Seconds between checks on a running course copy (PORTFOLIO_COPY_POLL_INTERVAL, default 2; bad values fall back to 2)."""
        import os
        raw = os.environ.get("PORTFOLIO_COPY_POLL_INTERVAL")
        try:
            return float(raw) if raw else 2.0
        except ValueError:
            return 2.0

    @property
    def copy_timeout_seconds(self) -> float:
        """How long to wait for one course copy before marking it failed (PORTFOLIO_COPY_TIMEOUT_SECONDS, default 900; bad values fall back to 900)."""
        import os
        raw = os.environ.get("PORTFOLIO_COPY_TIMEOUT_SECONDS")
        try:
            return float(raw) if raw else 900.0
        except ValueError:
            return 900.0


settings = PortfolioCopySettings()
