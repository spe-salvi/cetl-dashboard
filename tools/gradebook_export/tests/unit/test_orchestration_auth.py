"""Credential resolution for gradebook_export: automatic login only."""

from __future__ import annotations

import pytest

from elearning_shared import web_login
from tools.gradebook_export import orchestration
from tools.gradebook_export.exceptions import GradebookCanvasError


class _Job:
    def __init__(self):
        """Start with an empty event list."""
        self.events = []

    def emit(self, kind, **data):
        """Record an emitted event instead of queueing it."""
        self.events.append((kind, data))


@pytest.fixture
def env(monkeypatch):
    """Clear the backdoor login variables so each test sets exactly what it needs."""
    for k in ("CANVAS_BACKDOOR_URL", "CANVAS_ADMIN_USERNAME", "CANVAS_ADMIN_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _enable_auto(env):
    """Set all three backdoor login variables."""
    env.setenv("CANVAS_BACKDOOR_URL", "https://x/login")
    env.setenv("CANVAS_ADMIN_USERNAME", "u")
    env.setenv("CANVAS_ADMIN_PASSWORD", "p")


def _verify_ok(env):
    """Make the client's session check always pass."""
    env.setattr(orchestration.CanvasClient, "verify_web_session", lambda self: None)


async def _resolve(job):
    """Run _resolve_client with dummy Canvas settings."""
    return await orchestration._resolve_client(job, base_url="https://c.test", api_token="t")


async def test_automatic_login_seeds_the_client(env):
    """Cookies from the automatic login are loaded into the client, with the CSRF token decoded."""
    _enable_auto(env)
    _verify_ok(env)
    env.setattr(web_login, "acquire_web_session", lambda base: ("fresh", "csrf%2Ftok", "HeadlessChrome/1"))
    client = await _resolve(_Job())
    assert client._session.cookies.get("canvas_session") == "fresh"
    assert client._csrf_token == "csrf/tok"                       # decoded for the header


async def test_login_browser_user_agent_is_sent_with_the_cookies(env):
    """The login browser's User-Agent is used for cookie requests but not for API-token requests."""
    # Canvas refuses the MFA-completed session under any other User-Agent.
    _enable_auto(env)
    _verify_ok(env)
    env.setattr(web_login, "acquire_web_session", lambda base: ("s", "c", "HeadlessChrome/1"))
    client = await _resolve(_Job())
    assert client._session.headers["User-Agent"] == "HeadlessChrome/1"
    assert client._api_session.headers["User-Agent"] != "HeadlessChrome/1"


async def test_login_failure_gives_one_clear_error(env):
    """A Playwright/login failure becomes one 'Automatic Canvas login failed' error."""
    _enable_auto(env)
    def boom(base):
        """Simulate Playwright being unavailable."""
        raise RuntimeError("playwright unavailable")
    env.setattr(web_login, "acquire_web_session", boom)
    with pytest.raises(ValueError, match="Automatic Canvas login failed: playwright unavailable"):
        await _resolve(_Job())


async def test_rejected_session_gives_one_clear_error(env):
    """A session Canvas rejects on the check becomes one 'Automatic Canvas login failed' error."""
    _enable_auto(env)
    env.setattr(web_login, "acquire_web_session", lambda base: ("s", "c", "ua"))
    def verify(self):
        """Simulate Canvas refusing the session for MFA."""
        raise GradebookCanvasError(403, "Multi-factor authentication is required.")
    env.setattr(orchestration.CanvasClient, "verify_web_session", verify)
    with pytest.raises(ValueError, match="Automatic Canvas login failed"):
        await _resolve(_Job())


async def test_no_login_credentials_explains_what_to_configure(env):
    """Missing credentials produce an error naming the env vars to set."""
    with pytest.raises(ValueError) as exc_info:
        await _resolve(_Job())
    assert "CANVAS_ADMIN_TOTP_SECRET" in str(exc_info.value)
