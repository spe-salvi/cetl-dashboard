"""Unit tests for readygo_feed tool-local settings."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import ConfigError
from tools.readygo_feed.config import (
    DEFAULT_SEARCH_TERM,
    DEFAULT_SEMESTER_TYPE,
    ReadyGoSettings,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with none of the tool's env vars set."""
    for key in (
        "CANVAS_BASE_URL_BETA",
        "CANVAS_TOKEN_BETA",
        "READYGO_SEARCH_TERM",
        "READYGO_SEMESTER_TYPE",
        "READYGO_DEFAULT_TERM",
    ):
        monkeypatch.delenv(key, raising=False)


class TestBetaCredentials:
    def test_missing_beta_url_raises(self):
        """An unset CANVAS_BASE_URL_BETA raises ConfigError on access."""
        with pytest.raises(ConfigError):
            ReadyGoSettings().canvas_base_url_beta

    def test_reads_beta_url(self, monkeypatch):
        """The beta URL is read with its trailing slash stripped."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test/")
        assert ReadyGoSettings().canvas_base_url_beta == "https://beta.canvas.test"

    def test_missing_beta_token_raises(self):
        """An unset CANVAS_TOKEN_BETA raises ConfigError on access."""
        with pytest.raises(ConfigError):
            ReadyGoSettings().canvas_token_beta

    def test_reads_beta_token(self, monkeypatch):
        """The beta token is read as-is."""
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "tok123")
        assert ReadyGoSettings().canvas_token_beta == "tok123"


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


class TestSemesterType:
    def test_default(self):
        """With no env var the semester type is fa-sp."""
        assert ReadyGoSettings().semester_type == DEFAULT_SEMESTER_TYPE

    def test_custom_valid(self, monkeypatch):
        """A valid READYGO_SEMESTER_TYPE is used."""
        monkeypatch.setenv("READYGO_SEMESTER_TYPE", "summer")
        assert ReadyGoSettings().semester_type == "summer"

    def test_invalid_falls_back(self, monkeypatch):
        """An unknown semester type falls back to fa-sp."""
        monkeypatch.setenv("READYGO_SEMESTER_TYPE", "not-a-type")
        assert ReadyGoSettings().semester_type == DEFAULT_SEMESTER_TYPE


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
