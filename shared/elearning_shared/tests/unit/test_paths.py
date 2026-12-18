"""Unit tests for elearning_shared.paths — where the dashboard keeps its files."""

from __future__ import annotations

from pathlib import Path

import pytest

from elearning_shared import paths


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Clear every path-related variable so each test starts from the laptop layout."""
    for key in ("CETL_DATA_DIR", "CACHE_PATH", "ACTIVITY_DB_PATH", "PERMISSIONS_PATH", "LOG_DIR", "MY_TOOL_DATA_PATH"):
        monkeypatch.delenv(key, raising=False)


class TestLaptopLayout:
    """CETL_DATA_DIR unset: everything stays where it always was."""

    def test_no_data_root(self):
        """data_root() is None when CETL_DATA_DIR is unset."""
        assert paths.data_root() is None

    def test_cache_in_working_directory(self):
        """Without a data root the cache is cache.db in the working directory."""
        assert paths.cache_path() == Path("cache.db")

    def test_activity_log_in_working_directory(self):
        """Without a data root the activity log is activity.db in the working directory."""
        assert paths.activity_db_path() == Path("activity.db")

    def test_permissions_in_working_directory(self):
        """Without a data root permissions are permissions.json in the working directory."""
        assert paths.permissions_path() == Path("permissions.json")

    def test_logs_in_working_directory(self):
        """Without a data root logs go to ./logs."""
        assert paths.log_dir() == Path("logs")

    def test_tool_data_under_data(self):
        """Without a data root tool data goes to ./data/<tool>."""
        assert paths.tool_data_dir("lpi_management") == Path("data") / "lpi_management"

    def test_temp_uses_system_default(self):
        """Without a data root temp_dir() is None (system temp is used)."""
        assert paths.temp_dir() is None


class TestServerLayout:
    """CETL_DATA_DIR set: everything lives under that one folder."""

    def test_everything_under_the_data_root(self, monkeypatch, tmp_path):
        """With CETL_DATA_DIR set, cache, logs, tool data and temp all live under it."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path))
        assert paths.data_root() == tmp_path
        assert paths.cache_path() == tmp_path / "cache" / "cache.db"
        assert paths.activity_db_path() == tmp_path / "activity" / "activity.db"
        assert paths.permissions_path() == tmp_path / "permissions" / "permissions.json"
        assert (tmp_path / "activity").is_dir()
        assert paths.log_dir() == tmp_path / "logs"
        assert paths.tool_data_dir("lpi_management") == tmp_path / "data" / "lpi_management"
        assert paths.temp_dir() == tmp_path / "tmp"

    def test_cache_and_temp_folders_are_created(self, monkeypatch, tmp_path):
        """The cache and temp folders are created when first asked for."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path))
        paths.cache_path()
        paths.temp_dir()
        assert (tmp_path / "cache").is_dir()
        assert (tmp_path / "tmp").is_dir()


class TestOverrides:
    def test_explicit_settings_win_over_data_root(self, monkeypatch, tmp_path):
        """CACHE_PATH, LOG_DIR and a tool's override variable win over the data root."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path / "root"))
        monkeypatch.setenv("CACHE_PATH", str(tmp_path / "elsewhere.db"))
        monkeypatch.setenv("LOG_DIR", str(tmp_path / "my-logs"))
        monkeypatch.setenv("ACTIVITY_DB_PATH", str(tmp_path / "audit.db"))
        monkeypatch.setenv("MY_TOOL_DATA_PATH", str(tmp_path / "tool"))
        assert paths.cache_path() == tmp_path / "elsewhere.db"
        assert paths.log_dir() == tmp_path / "my-logs"
        assert paths.activity_db_path() == tmp_path / "audit.db"
        assert paths.tool_data_dir("my_tool", "MY_TOOL_DATA_PATH") == tmp_path / "tool"

    def test_blank_values_are_ignored(self, monkeypatch, tmp_path):
        """Blank override values are ignored."""
        monkeypatch.setenv("CETL_DATA_DIR", "  ")
        monkeypatch.setenv("CACHE_PATH", "")
        assert paths.data_root() is None
        assert paths.cache_path() == Path("cache.db")


class TestClearTempDir:
    def test_removes_leftover_job_folders(self, monkeypatch, tmp_path):
        """clear_temp_dir() removes leftover job folders and files in <root>/tmp."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path))
        tmp = paths.temp_dir()
        (tmp / "ge_abc").mkdir()
        (tmp / "ge_abc" / "gradebooks.zip").write_bytes(b"x")
        (tmp / "stray.txt").write_text("x")
        paths.clear_temp_dir()
        assert list(tmp.iterdir()) == []

    def test_leaves_the_rest_of_the_data_folder_alone(self, monkeypatch, tmp_path):
        """clear_temp_dir() leaves the rest of the data folder alone."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path))
        data = tmp_path / "data" / "lpi_management"
        data.mkdir(parents=True)
        (data / "section_master.xlsx").write_bytes(b"x")
        paths.clear_temp_dir()
        assert (data / "section_master.xlsx").exists()

    def test_does_nothing_without_a_data_root(self, tmp_path):
        """clear_temp_dir() does nothing when no data root is set."""
        # Never touches the system temp folder.
        paths.clear_temp_dir()
