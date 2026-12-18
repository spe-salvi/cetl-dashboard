"""Unit tests for config.py: env-driven copy timing settings."""

from __future__ import annotations

from tools.portfolio_copy.config import settings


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
