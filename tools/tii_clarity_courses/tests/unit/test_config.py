"""Unit tests for tii_clarity_courses tool-local settings."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import ConfigError
from tools.tii_clarity_courses.config import (
    DEFAULT_MAX_WORKERS,
    DEFAULT_TERMS,
    TiiClaritySettings,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start each test with none of this tool's env vars set."""
    for key in ("CANVAS_BASE_URL_BETA", "CANVAS_TOKEN_BETA", "TII_TERMS", "TII_MAX_WORKERS"):
        monkeypatch.delenv(key, raising=False)


class TestBetaCredentials:
    def test_missing_beta_url_raises(self):
        """An unset beta URL raises ConfigError."""
        with pytest.raises(ConfigError):
            TiiClaritySettings().canvas_base_url_beta

    def test_reads_beta_url(self, monkeypatch):
        """The beta URL is read with its trailing slash removed."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test/")
        assert TiiClaritySettings().canvas_base_url_beta == "https://beta.canvas.test"

    def test_missing_beta_token_raises(self):
        """An unset beta token raises ConfigError."""
        with pytest.raises(ConfigError):
            TiiClaritySettings().canvas_token_beta

    def test_reads_beta_token(self, monkeypatch):
        """The beta token is read as-is."""
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "tok123")
        assert TiiClaritySettings().canvas_token_beta == "tok123"


class TestTerms:
    def test_defaults(self):
        """With TII_TERMS unset the built-in term list is used."""
        assert TiiClaritySettings().terms == list(DEFAULT_TERMS)

    def test_custom(self, monkeypatch):
        """A comma-separated TII_TERMS is parsed, ignoring spaces."""
        monkeypatch.setenv("TII_TERMS", "101, 102,103")
        assert TiiClaritySettings().terms == [101, 102, 103]

    def test_empty_falls_back(self, monkeypatch):
        """A blank TII_TERMS falls back to the defaults."""
        monkeypatch.setenv("TII_TERMS", "   ")
        assert TiiClaritySettings().terms == list(DEFAULT_TERMS)

    def test_invalid_falls_back(self, monkeypatch):
        """Non-numeric TII_TERMS falls back to the defaults."""
        monkeypatch.setenv("TII_TERMS", "not,a,number")
        assert TiiClaritySettings().terms == list(DEFAULT_TERMS)


class TestTermsExtra:
    def test_trailing_comma_ignored(self, monkeypatch):
        """Empty entries from stray commas are skipped."""
        monkeypatch.setenv("TII_TERMS", "101,,102,")
        assert TiiClaritySettings().terms == [101, 102]

    def test_partly_invalid_falls_back_entirely(self, monkeypatch):
        """One bad entry makes the whole list fall back rather than scanning a partial list."""
        monkeypatch.setenv("TII_TERMS", "101,abc")
        assert TiiClaritySettings().terms == list(DEFAULT_TERMS)


class TestMaxWorkers:
    def test_default(self):
        """With TII_MAX_WORKERS unset the default of 20 is used."""
        assert TiiClaritySettings().max_workers == DEFAULT_MAX_WORKERS

    def test_custom(self, monkeypatch):
        """A numeric TII_MAX_WORKERS is used."""
        monkeypatch.setenv("TII_MAX_WORKERS", "8")
        assert TiiClaritySettings().max_workers == 8

    def test_invalid_falls_back(self, monkeypatch):
        """Non-numeric TII_MAX_WORKERS falls back to the default."""
        monkeypatch.setenv("TII_MAX_WORKERS", "not-a-number")
        assert TiiClaritySettings().max_workers == DEFAULT_MAX_WORKERS

    def test_zero_falls_back(self, monkeypatch):
        """Zero workers is rejected in favour of the default."""
        monkeypatch.setenv("TII_MAX_WORKERS", "0")
        assert TiiClaritySettings().max_workers == DEFAULT_MAX_WORKERS

    def test_negative_falls_back(self, monkeypatch):
        """A negative worker count is rejected in favour of the default."""
        monkeypatch.setenv("TII_MAX_WORKERS", "-3")
        assert TiiClaritySettings().max_workers == DEFAULT_MAX_WORKERS
