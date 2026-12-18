"""Unit tests for readygo_feed tool-local settings."""

from __future__ import annotations

import pytest

from tools.readygo_feed.config import (
    DEFAULT_SEARCH_TERM,
    ReadyGoSettings,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with none of the tool's env vars set."""
    for key in (
        "READYGO_SEARCH_TERM",
        "READYGO_DEFAULT_TERM",
    ):
        monkeypatch.delenv(key, raising=False)


class TestSearchTerm:
    def test_default(self):
        """With no env var the search term is "-OL-"."""
        assert ReadyGoSettings().search_term == DEFAULT_SEARCH_TERM

    def test_custom(self, monkeypatch):
        """READYGO_SEARCH_TERM overrides the default."""
        monkeypatch.setenv("READYGO_SEARCH_TERM", "-XY-")
        assert ReadyGoSettings().search_term == "-XY-"

    def test_empty_falls_back(self, monkeypatch):
        """An empty READYGO_SEARCH_TERM is treated as unset."""
        monkeypatch.setenv("READYGO_SEARCH_TERM", "")
        assert ReadyGoSettings().search_term == DEFAULT_SEARCH_TERM


class TestDefaultTerm:
    def test_default_none(self):
        """With no env var there is no default term."""
        assert ReadyGoSettings().default_term is None

    def test_custom(self, monkeypatch):
        """READYGO_DEFAULT_TERM is parsed as an int."""
        monkeypatch.setenv("READYGO_DEFAULT_TERM", "121")
        assert ReadyGoSettings().default_term == 121

    def test_invalid_falls_back_to_none(self, monkeypatch):
        """A non-numeric READYGO_DEFAULT_TERM is ignored."""
        monkeypatch.setenv("READYGO_DEFAULT_TERM", "not-a-number")
        assert ReadyGoSettings().default_term is None
