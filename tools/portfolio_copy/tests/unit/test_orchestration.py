"""
Unit tests for orchestration.py: choosing the Canvas client for the
requested env, and turning a service run into the job result dict.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import ConfigError
from tools.portfolio_copy import orchestration
from tools.portfolio_copy.orchestration import resolve_client, run_portfolio_copy
from tools.portfolio_copy.profiles import FACULTY_AWARDS, TENURE_PROMOTION

BASE_URL = "https://canvas.test"


class _FakeJob:
    """Minimal stand-in for a Job that just records emitted events."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, dict]] = []

    def emit(self, event_type: str, **data) -> None:
        """Record one event."""
        self.events.append((event_type, data))


def _client(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP calls all go to the given fake handler."""
    return CanvasClient(
        base_url=BASE_URL, token="t",  # noqa: S106
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _fa_handler(request: httpx.Request) -> httpx.Response:
    """Fake Canvas: account 213 has one portfolio, the rest are empty; writes succeed."""
    if request.method == "GET" and "/accounts/213/" in request.url.path:
        return httpx.Response(200, json=[{"id": 101, "name": "A", "course_code": "P-A"}])
    if request.method == "GET" and "/accounts/" in request.url.path:
        return httpx.Response(200, json=[])
    if request.method == "POST" and request.url.path.endswith("/courses"):
        return httpx.Response(200, json={"id": 999})
    if request.method == "POST":
        return httpx.Response(200, json={"id": 1})
    return httpx.Response(404, json={})


# ── resolve_client ──────────────────────────────────────────────────────────

def test_resolve_client_live_returns_injected_client():
    """'live' reuses the shared, injected client unchanged."""
    canvas = _client(_fa_handler)
    assert resolve_client("live", canvas) is canvas


def test_resolve_client_beta_uses_beta_credentials_and_shared_pool(monkeypatch):
    """'beta' builds a client for CANVAS_BASE_URL_BETA that borrows the injected client's connection pool."""
    monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test/")
    monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-token")
    canvas = _client(_fa_handler)
    beta = resolve_client("beta", canvas)
    assert beta is not canvas
    assert beta._base_url == "https://beta.canvas.test"
    assert beta.http_client is canvas.http_client


def test_resolve_client_test_uses_test_credentials(monkeypatch):
    """'test' builds a client for CANVAS_BASE_URL_TEST."""
    monkeypatch.setenv("CANVAS_BASE_URL_TEST", "https://test.canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN_TEST", "test-token")
    beta = resolve_client("test", _client(_fa_handler))
    assert beta._base_url == "https://test.canvas.test"


def test_resolve_client_unconfigured_beta_raises_config_error(monkeypatch):
    """Targeting beta with no beta URL set fails loudly instead of silently hitting live."""
    monkeypatch.delenv("CANVAS_BASE_URL_BETA", raising=False)
    monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
    with pytest.raises(ConfigError):
        resolve_client("beta", _client(_fa_handler))


# ── run_portfolio_copy ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_returns_rows_and_summary():
    """The job result holds one row dict per portfolio and the run totals."""
    job = _FakeJob()
    result = await run_portfolio_copy(job, FACULTY_AWARDS, False, "live", None, canvas=_client(_fa_handler))
    assert result["rows"] == [{
        "source_id": 101, "source_code": "P-A", "dest_id": 999, "success": True,
        "error": None, "email": None, "username": None,
    }]
    assert result["summary"] == {
        "dry_run": False, "env": "live", "profile": "faculty_awards",
        "portfolios_scanned": 1, "portfolios_not_found": 0,
        "copies_succeeded": 1, "copies_failed": 0, "sub_accounts_failed": [],
    }


@pytest.mark.asyncio
async def test_run_forwards_service_events_to_the_job():
    """Service progress events reach the job's stream, starting with 'start'."""
    job = _FakeJob()
    await run_portfolio_copy(job, FACULTY_AWARDS, True, "live", None, canvas=_client(_fa_handler))
    assert job.events[0][0] == "start"
    assert any(t == "progress" for t, _ in job.events)


@pytest.mark.asyncio
async def test_run_reports_failed_sub_accounts_in_summary():
    """Sub-accounts that could not be listed are named in summary.sub_accounts_failed."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Forbid account 214, otherwise behave like _fa_handler."""
        if "/accounts/214/" in request.url.path:
            return httpx.Response(403, json={})
        return _fa_handler(request)

    result = await run_portfolio_copy(_FakeJob(), FACULTY_AWARDS, True, "live", None, canvas=_client(handler))
    assert result["summary"]["sub_accounts_failed"] == ["Theology and Philosophy Portfolios"]


@pytest.mark.asyncio
async def test_run_passes_configured_poll_settings_to_service(monkeypatch):
    """The service gets the poll interval and timeout from the tool's env-driven settings."""
    monkeypatch.setenv("PORTFOLIO_COPY_POLL_INTERVAL", "0.5")
    monkeypatch.setenv("PORTFOLIO_COPY_TIMEOUT_SECONDS", "30")
    seen = {}
    real_service = orchestration.PortfolioCopyService

    def spy(**kwargs):
        """Capture the constructor arguments, then build the real service."""
        seen.update(kwargs)
        return real_service(**kwargs)

    monkeypatch.setattr(orchestration, "PortfolioCopyService", spy)
    await run_portfolio_copy(_FakeJob(), FACULTY_AWARDS, True, "live", None, canvas=_client(_fa_handler))
    assert (seen["copy_poll_interval"], seen["copy_timeout_seconds"]) == (0.5, 30.0)


@pytest.mark.asyncio
async def test_run_search_profile_without_emails_fails_the_job():
    """A search-mode run with no emails raises, so the job ends as failed rather than doing nothing."""
    with pytest.raises(ValueError):
        await run_portfolio_copy(_FakeJob(), TENURE_PROMOTION, True, "live", [], canvas=_client(_fa_handler))
