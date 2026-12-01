"""Unit tests for canvas_string_search's tool-local settings."""

from __future__ import annotations

import pytest

from tools.canvas_string_search.config import DEFAULT_LIBRARY_SEARCH_STRINGS, StringSearchSettings


@pytest.fixture
def clean_env(monkeypatch):
    """Start each test with LIBRARY_SEARCH_STRINGS unset."""
    monkeypatch.delenv("LIBRARY_SEARCH_STRINGS", raising=False)


class TestLibrarySearchStrings:
    def test_defaults_when_unset(self, clean_env):
        """With no env var, the built-in library fragments are used."""
        assert StringSearchSettings().library_search_strings == list(DEFAULT_LIBRARY_SEARCH_STRINGS)

    def test_defaults_when_empty_string(self, clean_env, monkeypatch):
        """An empty env var is treated as unset, not as 'search nothing'."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", "")
        assert StringSearchSettings().library_search_strings == list(DEFAULT_LIBRARY_SEARCH_STRINGS)

    def test_parses_comma_separated_list(self, clean_env, monkeypatch):
        """A comma-separated value becomes a list of fragments."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", "foo,bar, baz")
        assert StringSearchSettings().library_search_strings == ["foo", "bar", "baz"]

    def test_strips_whitespace_and_drops_empties(self, clean_env, monkeypatch):
        """Whitespace around entries is trimmed and blank entries are dropped."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", " foo , , bar ")
        assert StringSearchSettings().library_search_strings == ["foo", "bar"]

    def test_single_value(self, clean_env, monkeypatch):
        """A single value with no commas is a one-item list."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", "onlyterm")
        assert StringSearchSettings().library_search_strings == ["onlyterm"]

    def test_whitespace_only_falls_back_to_defaults(self, clean_env, monkeypatch):
        """A value of only spaces is treated as unset."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", "   ")
        assert StringSearchSettings().library_search_strings == list(DEFAULT_LIBRARY_SEARCH_STRINGS)
