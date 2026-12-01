"""Unit tests for config.py: env-driven copy timing settings and the beta/test availability check."""

from __future__ import annotations

import pytest

from tools.portfolio_copy.config import is_env_configured, settings


def test_poll_interval_defaults_to_two_seconds(monkeypatch):
    """With no env var set, copies are polled every 2 seconds."""
    monkeypatch.delenv("PORTFOLIO_COPY_POLL_INTERVAL", raising=False)
    assert settings.copy_poll_interval == 2.0


def test_poll_interval_reads_env(monkeypatch):
    """PORTFOLIO_COPY_POLL_INTERVAL overrides the poll interval."""
    monkeypatch.setenv("PORTFOLIO_COPY_POLL_INTERVAL", "5")
    assert settings.copy_poll_interval == 5.0


def test_poll_interval_bad_value_falls_back_to_default(monkeypatch):
    """A non-numeric poll interval falls back to 2 seconds instead of crashing."""
    monkeypatch.setenv("PORTFOLIO_COPY_POLL_INTERVAL", "soon")
    assert settings.copy_poll_interval == 2.0


def test_timeout_defaults_to_fifteen_minutes(monkeypatch):
    """With no env var set, each copy may take up to 900 seconds."""
    monkeypatch.delenv("PORTFOLIO_COPY_TIMEOUT_SECONDS", raising=False)
    assert settings.copy_timeout_seconds == 900.0


def test_timeout_bad_value_falls_back_to_default(monkeypatch):
    """A non-numeric timeout falls back to 900 seconds."""
    monkeypatch.setenv("PORTFOLIO_COPY_TIMEOUT_SECONDS", "forever")
    assert settings.copy_timeout_seconds == 900.0


def test_live_is_always_configured():
    """'live' uses the dashboard's main Canvas client, so it always counts as configured."""
    assert is_env_configured("live") is True


@pytest.mark.parametrize("env", ["beta", "test"])
def test_env_configured_only_with_url_and_token(monkeypatch, env):
    """beta/test count as configured only when both their URL and token are set."""
    suffix = env.upper()
    monkeypatch.setenv(f"CANVAS_BASE_URL_{suffix}", "https://x.test")
    monkeypatch.delenv(f"CANVAS_TOKEN_{suffix}", raising=False)
    assert is_env_configured(env) is False
    monkeypatch.setenv(f"CANVAS_TOKEN_{suffix}", "tok")
    assert is_env_configured(env) is True


def test_unknown_env_is_not_configured():
    """Any other env name is reported as not configured."""
    assert is_env_configured("production") is False
