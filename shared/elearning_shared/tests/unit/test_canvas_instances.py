"""Tests for canvas_instances: which Canvas a run uses."""

from __future__ import annotations

import pytest

from elearning_shared.clients.canvas_client import CanvasClient

from elearning_shared import canvas_instances as instance

LIVE = "https://school.instructure.com"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Only the live token is set unless a test adds more."""
    for name in ("CANVAS_BASE_URL_BETA", "CANVAS_BASE_URL_TEST", "CANVAS_TOKEN_BETA", "CANVAS_TOKEN_TEST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CANVAS_TOKEN", "live-token")


def test_derived_urls_use_the_live_token():
    """Beta and Test follow Instructure's naming and fall back to the live token."""
    assert instance.target("beta", LIVE) == ("https://school.beta.instructure.com", "live-token")
    assert instance.target("test", LIVE + "/") == ("https://school.test.instructure.com", "live-token")


def test_own_url_and_token_win(monkeypatch):
    """CANVAS_BASE_URL_<X> and CANVAS_TOKEN_<X> override the derived ones."""
    monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://canvas-beta.school.edu/")
    monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-token")
    assert instance.target("beta", LIVE) == ("https://canvas-beta.school.edu", "beta-token")


@pytest.mark.parametrize("live", ["https://canvas.school.edu", "https://a.b.instructure.com", ""])
def test_no_derived_url_for_other_hosts(live):
    """Only school.instructure.com has a derivable Beta."""
    assert instance.target("beta", live) is None


def test_live_and_unknown_have_no_target():
    """Live is the shared client, not a target; anything else is unknown."""
    assert instance.target("live", LIVE) is None
    assert instance.target("prod", LIVE) is None


def test_no_token_means_not_configured(monkeypatch):
    """Without any token Beta can't be used."""
    monkeypatch.delenv("CANVAS_TOKEN")
    assert instance.target("beta", LIVE) is None


async def test_client_for():
    """Live is the shared client itself; Beta is a new client on Beta without the persistent cache."""
    live = CanvasClient(base_url=LIVE, token="live-token", cache=object())
    try:
        assert instance.client_for("live", live) is live
        beta = instance.client_for("beta", live)
        assert beta.base_url == "https://school.beta.instructure.com"
        assert beta._cache is None and beta.http_client is live.http_client
        with pytest.raises(ValueError, match="CANVAS_BASE_URL_TEST"):
            instance.client_for("test", CanvasClient(base_url="https://canvas.school.edu", token="t",
                                                     http_client=live.http_client))
    finally:
        await live.close()
