"""Unit tests for gradebook_export's web_login availability check (the Playwright login itself is not run)."""

from __future__ import annotations

import pytest

from elearning_shared import web_login

_VARS = ("CANVAS_BACKDOOR_URL", "CANVAS_ADMIN_USERNAME", "CANVAS_ADMIN_PASSWORD")


@pytest.fixture
def all_set(monkeypatch):
    """Set all three backdoor login variables."""
    for name in _VARS:
        monkeypatch.setenv(name, "x")
    return monkeypatch


def test_available_when_all_three_vars_set(all_set):
    """With URL, username and password configured, auto-login is available."""
    assert web_login.auto_login_available() is True


@pytest.mark.parametrize("missing", _VARS)
def test_unavailable_when_any_var_missing(all_set, missing):
    """Dropping any one of the three variables makes auto-login unavailable."""
    all_set.delenv(missing)
    assert web_login.auto_login_available() is False


def test_empty_value_counts_as_missing(all_set):
    """A variable set to an empty string is treated as not configured."""
    all_set.setenv("CANVAS_ADMIN_PASSWORD", "")
    assert web_login.auto_login_available() is False


def test_totp_secret_is_not_required_to_report_available(all_set):
    """CANVAS_ADMIN_TOTP_SECRET is optional for the availability check (MFA may not be enforced)."""
    all_set.delenv("CANVAS_ADMIN_TOTP_SECRET", raising=False)
    assert web_login.auto_login_available() is True
