"""Unit tests for teacher_activity_report tool-local settings."""

from __future__ import annotations

import pytest

from tools.teacher_activity_report.config import (
    DEFAULT_COMMENT_WORKERS,
    DEFAULT_MAX_WORKERS,
    DEFAULT_SEARCH_TERM,
    TeacherActivitySettings,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Remove this tool's env vars so each test starts from the defaults."""
    for key in (
        "TAR_SEARCH_TERM", "TAR_MAX_WORKERS", "TAR_COMMENT_WORKERS",
    ):
        monkeypatch.delenv(key, raising=False)


class TestSearchTermAndWorkers:
    def test_search_term_defaults(self):
        """With TAR_SEARCH_TERM unset the marker is '-OL-'."""
        assert TeacherActivitySettings().search_term == DEFAULT_SEARCH_TERM

    def test_search_term_custom(self, monkeypatch):
        """TAR_SEARCH_TERM overrides the marker."""
        monkeypatch.setenv("TAR_SEARCH_TERM", "-ONLINE-")
        assert TeacherActivitySettings().search_term == "-ONLINE-"

    def test_max_workers_default(self):
        """With TAR_MAX_WORKERS unset the pool size is 20."""
        assert TeacherActivitySettings().max_workers == DEFAULT_MAX_WORKERS

    def test_max_workers_custom(self, monkeypatch):
        """TAR_MAX_WORKERS overrides the pool size."""
        monkeypatch.setenv("TAR_MAX_WORKERS", "10")
        assert TeacherActivitySettings().max_workers == 10

    def test_max_workers_invalid_falls_back(self, monkeypatch):
        """A non-numeric TAR_MAX_WORKERS falls back to the default."""
        monkeypatch.setenv("TAR_MAX_WORKERS", "not-a-number")
        assert TeacherActivitySettings().max_workers == DEFAULT_MAX_WORKERS

    def test_comment_workers_default(self):
        """With TAR_COMMENT_WORKERS unset the comment pool size is 5."""
        assert TeacherActivitySettings().comment_workers == DEFAULT_COMMENT_WORKERS

    def test_comment_workers_custom(self, monkeypatch):
        """TAR_COMMENT_WORKERS overrides the comment pool size."""
        monkeypatch.setenv("TAR_COMMENT_WORKERS", "2")
        assert TeacherActivitySettings().comment_workers == 2

    def test_blank_search_term_falls_back(self, monkeypatch):
        """A whitespace-only TAR_SEARCH_TERM is treated as unset."""
        monkeypatch.setenv("TAR_SEARCH_TERM", "   ")
        assert TeacherActivitySettings().search_term == DEFAULT_SEARCH_TERM

    def test_search_term_is_trimmed(self, monkeypatch):
        """Surrounding whitespace in TAR_SEARCH_TERM is stripped."""
        monkeypatch.setenv("TAR_SEARCH_TERM", "  -OL-  ")
        assert TeacherActivitySettings().search_term == "-OL-"

    def test_comment_workers_invalid_falls_back(self, monkeypatch):
        """A non-numeric TAR_COMMENT_WORKERS falls back to the default."""
        monkeypatch.setenv("TAR_COMMENT_WORKERS", "lots")
        assert TeacherActivitySettings().comment_workers == DEFAULT_COMMENT_WORKERS
