"""Unit tests for gradebook_export tool-local settings."""

from __future__ import annotations

import pytest

from tools.gradebook_export.config import GradebookExportSettings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Clear every env var these settings read so each test starts from defaults."""
    for key in (
        "ENROLLMENT_TERM_ID", "STOP_ON_ERROR", "OUTPUT_ZIP",
        "MAX_CONCURRENT_EXPORTS", "POLL_INITIAL_WAIT", "POLL_INTERVAL", "POLL_MAX_WAIT",
        "CANVAS_USERNAME", "CANVAS_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)


class TestNoUsernamePassword:
    def test_settings_has_no_username_or_password_property(self):
        """The settings deliberately expose no Canvas username or password."""
        # The auth substitution is deliberate: this tool never stores a
        # live Canvas username/password server-side.
        s = GradebookExportSettings()
        assert not hasattr(s, "canvas_username")
        assert not hasattr(s, "canvas_password")


class TestTermAndStopOnError:
    def test_default_term_id_none_by_default(self):
        """With ENROLLMENT_TERM_ID unset, the default term is None (all terms)."""
        assert GradebookExportSettings().default_term_id is None

    def test_default_term_id_reads_env(self, monkeypatch):
        """ENROLLMENT_TERM_ID is read as an integer."""
        monkeypatch.setenv("ENROLLMENT_TERM_ID", "118")
        assert GradebookExportSettings().default_term_id == 118

    def test_default_stop_on_error_false_by_default(self):
        """Stop-on-error is off by default."""
        assert GradebookExportSettings().default_stop_on_error is False

    def test_default_stop_on_error_true(self, monkeypatch):
        """STOP_ON_ERROR=true turns stop-on-error on."""
        monkeypatch.setenv("STOP_ON_ERROR", "true")
        assert GradebookExportSettings().default_stop_on_error is True


class TestConcurrencyAndPolling:
    def test_defaults(self):
        """Concurrency and polling settings have the documented defaults."""
        s = GradebookExportSettings()
        assert s.max_concurrent_exports == 20
        assert s.poll_initial_wait == 3
        assert s.poll_interval == 4
        assert s.poll_max_wait == 300

    def test_overrides(self, monkeypatch):
        """Each concurrency/polling env var overrides its default."""
        monkeypatch.setenv("MAX_CONCURRENT_EXPORTS", "2")
        monkeypatch.setenv("POLL_INITIAL_WAIT", "1")
        monkeypatch.setenv("POLL_INTERVAL", "1")
        monkeypatch.setenv("POLL_MAX_WAIT", "10")
        s = GradebookExportSettings()
        assert s.max_concurrent_exports == 2
        assert s.poll_initial_wait == 1
        assert s.poll_interval == 1
        assert s.poll_max_wait == 10

    def test_invalid_falls_back(self, monkeypatch):
        """A non-numeric value falls back to the default rather than crashing."""
        monkeypatch.setenv("MAX_CONCURRENT_EXPORTS", "not-a-number")
        assert GradebookExportSettings().max_concurrent_exports == 20

    def test_blank_falls_back(self, monkeypatch):
        """A whitespace-only value is treated as unset."""
        monkeypatch.setenv("POLL_MAX_WAIT", "   ")
        assert GradebookExportSettings().poll_max_wait == 300


class TestStopOnErrorParsing:
    @pytest.mark.parametrize("raw", ["1", "TRUE", " yes "])
    def test_truthy_spellings(self, monkeypatch, raw):
        """1 / true / yes (any case, padded) all turn stop-on-error on."""
        monkeypatch.setenv("STOP_ON_ERROR", raw)
        assert GradebookExportSettings().default_stop_on_error is True

    @pytest.mark.parametrize("raw", ["0", "false", "on", ""])
    def test_anything_else_is_false(self, monkeypatch, raw):
        """Any other value, including 'on', leaves stop-on-error off."""
        monkeypatch.setenv("STOP_ON_ERROR", raw)
        assert GradebookExportSettings().default_stop_on_error is False


class TestOutputZip:
    def test_default_filename(self):
        """The archive is called gradebooks.zip unless OUTPUT_ZIP says otherwise."""
        assert GradebookExportSettings().output_zip_filename == "gradebooks.zip"

    def test_override(self, monkeypatch):
        """OUTPUT_ZIP renames the archive."""
        monkeypatch.setenv("OUTPUT_ZIP", "fall.zip")
        assert GradebookExportSettings().output_zip_filename == "fall.zip"

    def test_empty_term_id_means_all_terms(self, monkeypatch):
        """An empty ENROLLMENT_TERM_ID is the same as unset (all terms)."""
        monkeypatch.setenv("ENROLLMENT_TERM_ID", "")
        assert GradebookExportSettings().default_term_id is None
