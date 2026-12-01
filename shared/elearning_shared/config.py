"""
Environment-based configuration for the CETL dashboard.

All settings are read from environment variables, with support for ``.env``
files via ``python-dotenv``. Missing required variables raise ``ConfigError``
at access time — not at import time — so the error message clearly identifies
which variable is missing, and tools that never touch a given credential
never trigger its check.

Required variables (Canvas REST API)
------------------------------------
CANVAS_BASE_URL        Canvas instance URL (e.g. https://canvas.example.edu)
CANVAS_TOKEN           Canvas API access token
CANVAS_ACCOUNT_ID      Root or sub-account ID for account-scoped calls

Optional test/beta/prod environment switching
-----------------------------------------------
Set ``CANVAS_ENV`` to ``test``, ``beta``, or ``prod`` to select between three
separate base-URL/token pairs instead of the plain ``CANVAS_BASE_URL`` /
``CANVAS_TOKEN`` above, so a run against TEST can never accidentally pick up
PROD's token::

    CANVAS_ENV             test | beta | prod
    CANVAS_BASE_URL_TEST   CANVAS_TOKEN_TEST
    CANVAS_BASE_URL_BETA   CANVAS_TOKEN_BETA
    CANVAS_BASE_URL_PROD   CANVAS_TOKEN_PROD

This is entirely additive: ``CANVAS_ENV`` is unset by default, and
``canvas_base_url`` / ``canvas_token`` fall straight through to the plain
``CANVAS_BASE_URL`` / ``CANVAS_TOKEN`` variables exactly as before. Every
tool that predates this option keeps working with zero changes to its own
``.env``; only a tool whose ``.env`` sets ``CANVAS_ENV`` opts into the split.

Required variables (LTI — only for tools using the New Quiz service)
--------------------------------------------------------------------
CANVAS_BACKDOOR_URL    Canvas direct login URL for admin backdoor access
CANVAS_ADMIN_USERNAME  Admin username for backdoor login
CANVAS_ADMIN_PASSWORD  Admin password for backdoor login

Optional variables
-------------------
CANVAS_ADMIN_TOTP_SECRET  Base32 TOTP secret for the backdoor account's
                           authenticator-app MFA enrollment. Only needed
                           if that account has MFA enabled; the login
                           flow fails with a clear error if Canvas asks
                           for a code and this isn't set.

Deployment variables (set in the server's environment, not in .env)
-------------------------------------------------------------------
CETL_ENV_FILE          Path to the .env file, when it lives outside the
                       code folder.
CETL_DATA_DIR          Folder for the cache, logs, tool data and temp
                       files — see ``elearning_shared.paths``. (May also
                       be set inside the .env file.)

Extending for tool-specific settings
------------------------------------
Tools with their own env vars should define a subclass in the tool's
own config module and expose their own singleton::

    # tools/portfolio_provisioning/config.py
    from elearning_shared.config import Settings, require_env

    class PortfolioSettings(Settings):
        @property
        def portfolio_template_id(self) -> int:
            return int(require_env("PORTFOLIO_TEMPLATE_ID"))

    settings = PortfolioSettings()

Usage
-----
    from elearning_shared.config import settings

    client = CanvasClient(
        base_url=settings.canvas_base_url,
        token=settings.canvas_token,
    )
"""

from __future__ import annotations

import os
from enum import Enum

from dotenv import load_dotenv

from elearning_shared.demo import apply_demo_env
from elearning_shared.exceptions import ConfigError

# CETL_ENV_FILE points at a .env kept outside the code folder (on the
# server); unset, python-dotenv finds the .env next to the code as before.
load_dotenv(os.environ.get("CETL_ENV_FILE") or None)

# DEMO_MODE=1 swaps in demo Canvas settings and a separate data folder
# (see elearning_shared.demo). It runs after .env so it wins over it.
apply_demo_env()


class CanvasEnv(str, Enum):
    """
    The three Canvas deployment tiers a tool can target via ``CANVAS_ENV``.

    Selected by the optional ``CANVAS_ENV`` environment variable and used by
    ``Settings.canvas_base_url`` / ``Settings.canvas_token`` to pick the
    matching ``_TEST`` / ``_BETA`` / ``_PROD`` credential pair. Tools that
    never set ``CANVAS_ENV`` never construct this and are unaffected.
    """

    TEST = "test"
    BETA = "beta"
    PROD = "prod"


def require_env(key: str) -> str:
    """
    Return the value of an environment variable, raising ``ConfigError`` if unset.

    Exposed for tool subclasses of ``Settings`` that add their own required
    environment variables — reuse this to get the same error shape as the
    base class.

    Raises
    ------
    ConfigError
        If the variable is not set or is an empty string.
    """
    value = os.environ.get(key)
    if not value:
        raise ConfigError(
            f"Missing required environment variable: {key!r}. "
            f"Add it to your .env file or set it in the environment."
        )
    return value


class Settings:
    """
    Lazy accessor for application configuration.

    Each property reads from the environment on access, so missing variables
    are reported with a clear error at the point of use — not at import
    time. This means a tool that never accesses an LTI property will never
    see an error even if the LTI env vars are unset.

    Subclass this in tool-specific config modules to add tool-scoped
    environment variables.
    """

    # ------------------------------------------------------------------
    # Canvas REST API
    # ------------------------------------------------------------------

    @property
    def canvas_env(self) -> CanvasEnv | None:
        """
        The selected test/beta/prod tier, or ``None`` if ``CANVAS_ENV`` is
        unset.

        ``None`` means "not using the environment split" — callers should
        treat that as the plain ``CANVAS_BASE_URL`` / ``CANVAS_TOKEN`` mode,
        not as an error.
        """
        raw = os.environ.get("CANVAS_ENV")
        if not raw:
            return None
        try:
            return CanvasEnv(raw.strip().lower())
        except ValueError as exc:
            valid = ", ".join(e.value for e in CanvasEnv)
            raise ConfigError(
                f"Invalid CANVAS_ENV value {raw!r}. Must be one of: {valid}."
            ) from exc

    @property
    def canvas_base_url(self) -> str:
        """
        Canvas instance base URL, e.g. https://canvas.example.edu

        When ``CANVAS_ENV`` is set, reads the matching ``CANVAS_BASE_URL_TEST``
        / ``_BETA`` / ``_PROD`` variable instead. When unset (the default),
        reads the plain ``CANVAS_BASE_URL`` exactly as before.
        """
        env = self.canvas_env
        if env is None:
            return require_env("CANVAS_BASE_URL")
        return require_env(f"CANVAS_BASE_URL_{env.value.upper()}").rstrip("/")

    @property
    def canvas_token(self) -> str:
        """
        Canvas API Bearer token.

        When ``CANVAS_ENV`` is set, reads the matching ``CANVAS_TOKEN_TEST``
        / ``_BETA`` / ``_PROD`` variable instead. When unset (the default),
        reads the plain ``CANVAS_TOKEN`` exactly as before.
        """
        env = self.canvas_env
        if env is None:
            return require_env("CANVAS_TOKEN")
        return require_env(f"CANVAS_TOKEN_{env.value.upper()}")

    @property
    def canvas_account_id(self) -> int:
        """
        Root or sub-account ID used for account-scoped API calls.

        Not split by ``CANVAS_ENV`` — a single ``CANVAS_ACCOUNT_ID`` applies
        regardless of which Canvas tier is selected, matching the reference
        ``publish_courses`` tool this option was promoted from.
        """
        return int(require_env("CANVAS_ACCOUNT_ID"))

    # ------------------------------------------------------------------
    # LTI backdoor (New Quiz service, Playwright-driven login)
    # ------------------------------------------------------------------

    @property
    def canvas_backdoor_url(self) -> str:
        """Canvas direct login URL for the admin backdoor."""
        return require_env("CANVAS_BACKDOOR_URL")

    @property
    def canvas_admin_username(self) -> str:
        """Admin username for Canvas backdoor login."""
        return require_env("CANVAS_ADMIN_USERNAME")

    @property
    def canvas_admin_password(self) -> str:
        """Admin password for Canvas backdoor login."""
        return require_env("CANVAS_ADMIN_PASSWORD")

    @property
    def canvas_admin_totp_secret(self) -> str | None:
        """
        Base32 TOTP secret for the backdoor admin account's authenticator
        app MFA enrollment.

        Optional — returns None (rather than raising) when unset, so the
        login flow can tell the difference between "this account has no
        MFA" and "MFA is on but misconfigured," and fail with a clear
        message only in the latter case.
        """
        return os.environ.get("CANVAS_ADMIN_TOTP_SECRET") or None


settings = Settings()
