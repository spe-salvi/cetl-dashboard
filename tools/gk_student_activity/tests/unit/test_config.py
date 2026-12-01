"""Unit tests for gk_student_activity tool-local settings."""

from __future__ import annotations

import pytest

from tools.gk_student_activity.config import DEFAULT_SEARCH_TERM, GkActivitySettings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with GK_ACTIVITY_SEARCH_TERM unset."""
    monkeypatch.delenv("GK_ACTIVITY_SEARCH_TERM", raising=False)


class TestSearchTerm:
    def test_defaults_when_unset(self):
        """With the env var unset, the built-in default (-GK) is used."""
        assert GkActivitySettings().search_term == DEFAULT_SEARCH_TERM == "-GK"

    def test_defaults_when_blank(self, monkeypatch):
        """A whitespace-only value falls back to the default."""
        monkeypatch.setenv("GK_ACTIVITY_SEARCH_TERM", "   ")
        assert GkActivitySettings().search_term == DEFAULT_SEARCH_TERM

    def test_reads_custom_value(self, monkeypatch):
        """A set value is used, trimmed."""
        monkeypatch.setenv("GK_ACTIVITY_SEARCH_TERM", " -GKC ")
        assert GkActivitySettings().search_term == "-GKC"
