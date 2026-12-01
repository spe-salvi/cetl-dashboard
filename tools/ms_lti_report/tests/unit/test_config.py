"""Unit tests for ms_lti_report tool-local settings."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import ConfigError
from tools.ms_lti_report.config import DEFAULT_MAX_WORKERS, MsLtiSettings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with none of this tool's env vars set."""
    for key in ("CANVAS_BASE_URL_BETA", "CANVAS_TOKEN_BETA", "MS_LTI_MAX_WORKERS"):
        monkeypatch.delenv(key, raising=False)


class TestBetaCredentials:
    def test_missing_beta_url_raises(self):
        """Reading the beta URL with CANVAS_BASE_URL_BETA unset raises ConfigError."""
        with pytest.raises(ConfigError):
            MsLtiSettings().canvas_base_url_beta

    def test_reads_beta_url(self, monkeypatch):
        """The beta URL is read from the env with its trailing slash stripped."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test/")
        assert MsLtiSettings().canvas_base_url_beta == "https://beta.canvas.test"

    def test_missing_beta_token_raises(self):
        """Reading the beta token with CANVAS_TOKEN_BETA unset raises ConfigError."""
        with pytest.raises(ConfigError):
            MsLtiSettings().canvas_token_beta

    def test_reads_beta_token(self, monkeypatch):
        """The beta token is read from the env as-is."""
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "tok123")
        assert MsLtiSettings().canvas_token_beta == "tok123"


class TestMaxWorkers:
    def test_default(self):
        """With MS_LTI_MAX_WORKERS unset, the default worker count is used."""
        assert MsLtiSettings().max_workers == DEFAULT_MAX_WORKERS

    def test_custom(self, monkeypatch):
        """A valid MS_LTI_MAX_WORKERS value is used."""
        monkeypatch.setenv("MS_LTI_MAX_WORKERS", "12")
        assert MsLtiSettings().max_workers == 12

    def test_invalid_falls_back(self, monkeypatch):
        """A non-numeric MS_LTI_MAX_WORKERS falls back to the default."""
        monkeypatch.setenv("MS_LTI_MAX_WORKERS", "not-a-number")
        assert MsLtiSettings().max_workers == DEFAULT_MAX_WORKERS

    def test_zero_falls_back(self, monkeypatch):
        """A worker count of zero falls back to the default."""
        monkeypatch.setenv("MS_LTI_MAX_WORKERS", "0")
        assert MsLtiSettings().max_workers == DEFAULT_MAX_WORKERS

    def test_negative_falls_back(self, monkeypatch):
        """A negative worker count falls back to the default."""
        monkeypatch.setenv("MS_LTI_MAX_WORKERS", "-5")
        assert MsLtiSettings().max_workers == DEFAULT_MAX_WORKERS

    def test_empty_string_uses_default(self, monkeypatch):
        """An empty MS_LTI_MAX_WORKERS is treated as unset."""
        monkeypatch.setenv("MS_LTI_MAX_WORKERS", "")
        assert MsLtiSettings().max_workers == DEFAULT_MAX_WORKERS
