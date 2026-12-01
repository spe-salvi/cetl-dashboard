"""Unit tests for ol_student_activity tool-local settings."""

from __future__ import annotations

import pytest

from tools.ol_student_activity.config import (
    DEFAULT_FAILING_THRESHOLD,
    DEFAULT_SEARCH_TERM,
    OlActivitySettings,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with neither OL_ACTIVITY_* env var set."""
    monkeypatch.delenv("OL_ACTIVITY_SEARCH_TERM", raising=False)
    monkeypatch.delenv("OL_ACTIVITY_FAILING_THRESHOLD", raising=False)


class TestSearchTerm:
    def test_defaults_when_unset(self):
        """With the env var unset, the built-in default is used."""
        assert OlActivitySettings().search_term == DEFAULT_SEARCH_TERM

    def test_defaults_when_blank(self, monkeypatch):
        """A whitespace-only value falls back to the default."""
        monkeypatch.setenv("OL_ACTIVITY_SEARCH_TERM", "   ")
        assert OlActivitySettings().search_term == DEFAULT_SEARCH_TERM

    def test_reads_custom_value(self, monkeypatch):
        """A set value is used."""
        monkeypatch.setenv("OL_ACTIVITY_SEARCH_TERM", "-ONLINE-")
        assert OlActivitySettings().search_term == "-ONLINE-"


class TestFailingThreshold:
    def test_defaults_when_unset(self):
        """With the env var unset, the built-in default is used."""
        assert OlActivitySettings().failing_threshold == DEFAULT_FAILING_THRESHOLD

    def test_reads_custom_value(self, monkeypatch):
        """A set value is used."""
        monkeypatch.setenv("OL_ACTIVITY_FAILING_THRESHOLD", "70")
        assert OlActivitySettings().failing_threshold == 70.0

    def test_invalid_value_falls_back_to_default(self, monkeypatch):
        """A non-numeric threshold falls back to the default."""
        monkeypatch.setenv("OL_ACTIVITY_FAILING_THRESHOLD", "not-a-number")
        assert OlActivitySettings().failing_threshold == DEFAULT_FAILING_THRESHOLD
