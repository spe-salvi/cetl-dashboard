"""Unit tests for download_course_content's env-var settings."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import ConfigError

from tools.download_course_content.config import DownloadCourseContentSettings


@pytest.fixture
def cfg(monkeypatch):
    """A settings object with all of this tool's env vars cleared."""
    for key in (
        "ZIP_PASSWORD", "CANVAS_TERM_ID", "OUTPUT_ZIP", "EXPORT_CONCURRENCY",
        "DOWNLOAD_CONCURRENCY", "POLL_INTERVAL", "EXPORT_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)
    return DownloadCourseContentSettings()


def test_defaults_when_env_unset(cfg):
    """With nothing set, the documented defaults apply and there is no default term."""
    assert cfg.default_term_id is None
    assert cfg.output_zip_filename == "canvas_course_backups.zip"
    assert cfg.export_concurrency == 20
    assert cfg.download_concurrency == 20
    assert cfg.poll_interval == 2.0
    assert cfg.export_timeout_seconds == 1800.0


def test_zip_password_is_required(cfg):
    """A missing ZIP_PASSWORD raises ConfigError (shown as HTTP 503 / a failed job)."""
    with pytest.raises(ConfigError):
        _ = cfg.zip_password


def test_env_values_override_defaults(cfg, monkeypatch):
    """Each env var, when set, replaces its default."""
    monkeypatch.setenv("ZIP_PASSWORD", "pw")
    monkeypatch.setenv("CANVAS_TERM_ID", "117")
    monkeypatch.setenv("EXPORT_CONCURRENCY", "3")
    monkeypatch.setenv("DOWNLOAD_CONCURRENCY", "4")
    monkeypatch.setenv("POLL_INTERVAL", "0.5")
    monkeypatch.setenv("EXPORT_TIMEOUT_SECONDS", "60")

    assert cfg.zip_password == "pw"
    assert cfg.default_term_id == 117
    assert (cfg.export_concurrency, cfg.download_concurrency) == (3, 4)
    assert (cfg.poll_interval, cfg.export_timeout_seconds) == (0.5, 60.0)


def test_non_numeric_tuning_values_fall_back_to_defaults(cfg, monkeypatch):
    """A typo in a numeric env var uses the default instead of crashing the run."""
    monkeypatch.setenv("EXPORT_CONCURRENCY", "lots")
    monkeypatch.setenv("POLL_INTERVAL", "fast")
    assert cfg.export_concurrency == 20
    assert cfg.poll_interval == 2.0


@pytest.mark.parametrize("raw,expected", [("../../evil.zip", "evil.zip"), ("backups/fall.zip", "fall.zip")])
def test_output_zip_keeps_only_the_filename(cfg, monkeypatch, raw, expected):
    """Folder parts of OUTPUT_ZIP are dropped so the archive always lands in the job's own temp folder."""
    monkeypatch.setenv("OUTPUT_ZIP", raw)
    assert cfg.output_zip_filename == expected


def test_blank_output_zip_uses_default_name(cfg, monkeypatch):
    """An empty OUTPUT_ZIP doesn't produce a nameless archive."""
    monkeypatch.setenv("OUTPUT_ZIP", "")
    assert cfg.output_zip_filename == "canvas_course_backups.zip"
