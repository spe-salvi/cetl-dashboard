"""Unit tests for ms_lti_report tool-local settings."""

from __future__ import annotations

import pytest

from tools.ms_lti_report.config import DEFAULT_MAX_WORKERS, MsLtiSettings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with none of this tool's env vars set."""
    for key in ("MS_LTI_MAX_WORKERS",):
        monkeypatch.delenv(key, raising=False)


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
