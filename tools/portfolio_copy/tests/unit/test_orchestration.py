"""
Unit tests for orchestration.py: turning a service run into the job result dict.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.portfolio_copy import orchestration
from tools.portfolio_copy.orchestration import run_portfolio_copy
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
    """Fake Canvas: every account exists; account 213 has one portfolio, the rest are empty; writes succeed."""
    if request.method == "GET" and request.url.path.rstrip("/").split("/")[-2] == "accounts":
        return httpx.Response(200, json={"id": 1})
    if request.method == "GET" and "/accounts/213/" in request.url.path:
        return httpx.Response(200, json=[{"id": 101, "name": "A", "course_code": "P-A"}])
    if request.method == "GET" and "/accounts/" in request.url.path:
        return httpx.Response(200, json=[])
    if request.method == "POST" and request.url.path.endswith("/courses"):
        return httpx.Response(200, json={"id": 999})
    if request.method == "POST":
        return httpx.Response(200, json={"id": 1})
    return httpx.Response(404, json={})


# ── run_portfolio_copy ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_returns_rows_and_summary():
    """The job result holds one row dict per portfolio and the run totals."""
    job = _FakeJob()
    result = await run_portfolio_copy(job, FACULTY_AWARDS, False, None, canvas=_client(_fa_handler))
    assert result["rows"] == [{
        "source_id": 101, "source_code": "P-A", "dest_id": 999, "success": True,
        "error": None, "email": None, "username": None, "deleted_ids": [],
    }]
    assert result["summary"] == {
        "dry_run": False, "profile": "faculty_awards",
        "portfolios_scanned": 1, "portfolios_not_found": 0,
        "copies_succeeded": 1, "copies_failed": 0, "sub_accounts_failed": [],
        "overwrite": False, "old_courses_deleted": 0,
    }



@pytest.mark.asyncio
async def test_run_forwards_service_events_to_the_job():
    """Service progress events reach the job's stream, starting with 'start'."""
    job = _FakeJob()
    await run_portfolio_copy(job, FACULTY_AWARDS, True, None, canvas=_client(_fa_handler))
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

    result = await run_portfolio_copy(_FakeJob(), FACULTY_AWARDS, True, None, canvas=_client(handler))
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
    await run_portfolio_copy(_FakeJob(), FACULTY_AWARDS, True, None, canvas=_client(_fa_handler))
    assert (seen["copy_poll_interval"], seen["copy_timeout_seconds"]) == (0.5, 30.0)


@pytest.mark.asyncio
async def test_run_search_profile_without_emails_fails_the_job():
    """A search-mode run with no emails raises, so the job ends as failed rather than doing nothing."""
    with pytest.raises(ValueError):
        await run_portfolio_copy(_FakeJob(), TENURE_PROMOTION, True, [], canvas=_client(_fa_handler))
