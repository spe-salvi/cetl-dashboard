"""
Tool-local settings for portfolio_copy.

This tool genuinely needs a **per-request** live/beta/test toggle (a
form field on every run) rather than the static, process-wide
``CANVAS_ENV`` switch used by delete_inactive/publish_courses/
portfolio_provisioning: an operator previewing a batch of course
copies wants to point one specific run at beta before trusting it
against live, without restarting the dashboard process or touching
its .env. This mirrors ms_lti_report's / teacher_activity_report's /
tii_clarity_courses' precedent for the same shape of requirement.

Reuses the CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA (and _TEST) naming
convention CANVAS_ENV would use for its own tiers, WITHOUT using
CANVAS_ENV's static per-process switch machinery — a request naming
"beta" or "test" here always resolves against these variables,
independent of whatever CANVAS_ENV (if any) the process was started
with.
"""

from __future__ import annotations

from elearning_shared.config import Settings, require_env


class PortfolioCopySettings(Settings):
    """Shared settings plus the beta/test Canvas credentials and copy-polling knobs this tool reads from the environment."""

    @property
    def canvas_base_url_beta(self) -> str:
        """Beta Canvas URL (CANVAS_BASE_URL_BETA), without a trailing slash. Raises ConfigError if unset."""
        return require_env("CANVAS_BASE_URL_BETA").rstrip("/")

    @property
    def canvas_token_beta(self) -> str:
        """Beta Canvas API token (CANVAS_TOKEN_BETA). Raises ConfigError if unset."""
        return require_env("CANVAS_TOKEN_BETA")

    @property
    def canvas_base_url_test(self) -> str:
        """Test Canvas URL (CANVAS_BASE_URL_TEST), without a trailing slash. Raises ConfigError if unset."""
        return require_env("CANVAS_BASE_URL_TEST").rstrip("/")

    @property
    def canvas_token_test(self) -> str:
        """Test Canvas API token (CANVAS_TOKEN_TEST). Raises ConfigError if unset."""
        return require_env("CANVAS_TOKEN_TEST")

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


def is_env_configured(env: str) -> bool:
    """True if the given env's URL/token pair is available. 'live' is always configured (it's the DI-injected default client)."""
    if env == "live":
        return True
    try:
        if env == "beta":
            settings.canvas_base_url_beta
            settings.canvas_token_beta
        elif env == "test":
            settings.canvas_base_url_test
            settings.canvas_token_test
        else:
            return False
    except Exception:
        return False
    return True
