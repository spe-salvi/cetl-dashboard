"""Unit tests for storage.py's persistent-file operations."""

import os

import pytest

from tools.lpi_management import storage


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Point storage at a fresh tmp folder so tests never touch the real data/ directory."""
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "lpi_management")
    monkeypatch.setattr(storage, "REPLACE_BASE_DELAY_SECONDS", 0)
    yield
    storage.clear_all()


def _flaky_replace(monkeypatch, failures: int):
    """Make os.replace raise PermissionError `failures` times before working; returns the call log."""
    real_replace = os.replace
    calls = []

    def fake_replace(src, dst):
        """Fail like a Windows file lock for the first few calls, then really rename."""
        calls.append((src, dst))
        if len(calls) <= failures:
            raise PermissionError(13, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", fake_replace)
    return calls


def _leftover_temp_files():
    """Any .<name>.* temp files _write_atomic left behind in the data folder."""
    return [p.name for p in storage.DATA_DIR.iterdir() if p.name.startswith(".")]


def test_nat_sci_core_round_trip():
    """Nat Sci Core can be saved, described, and deleted; deleting twice reports False."""
    assert storage.get_nat_sci_core_info() is None
    saved = storage.save_nat_sci_core(b"hello")
    assert saved.name == storage.NAT_SCI_CORE_FILENAME
    assert saved.size_bytes == 5
    info = storage.get_nat_sci_core_info()
    assert info.size_bytes == 5
    assert storage.delete_nat_sci_core() is True
    assert storage.get_nat_sci_core_info() is None
    assert storage.delete_nat_sci_core() is False


def test_nat_sci_core_replace_overwrites():
    """Saving Nat Sci Core again replaces the stored bytes."""
    storage.save_nat_sci_core(b"one")
    storage.save_nat_sci_core(b"two-longer")
    assert storage.get_nat_sci_core_info().size_bytes == len(b"two-longer")
    assert storage.get_nat_sci_core_path().read_bytes() == b"two-longer"


def test_section_master_round_trip():
    """Section Master can be saved, described, and deleted."""
    assert storage.get_section_master_info() is None
    storage.save_section_master(b"xlsx-bytes")
    assert storage.get_section_master_info().size_bytes == len(b"xlsx-bytes")
    assert storage.delete_section_master() is True
    assert storage.delete_section_master() is False


def test_uploaded_at_is_an_iso_utc_timestamp():
    """uploaded_at is ISO 8601 with a UTC offset, as the frontend expects."""
    saved = storage.save_section_master(b"x")
    assert saved.uploaded_at.endswith("+00:00")


def test_history_files_keyed_by_filename():
    """Different filenames are stored side by side and can be deleted one at a time."""
    assert storage.list_history_files() == []
    storage.save_history_file("evaluation_list_Fa25.csv", b"a,b,c")
    storage.save_history_file("evaluation_list_Sp26.csv", b"d,e,f")
    names = sorted(f.name for f in storage.list_history_files())
    assert names == ["evaluation_list_Fa25.csv", "evaluation_list_Sp26.csv"]
    assert storage.delete_history_file("evaluation_list_Fa25.csv") is True
    assert [f.name for f in storage.list_history_files()] == ["evaluation_list_Sp26.csv"]
    assert storage.delete_history_file("nonexistent.csv") is False


def test_history_file_replace_by_same_name():
    """Uploading a history file with an existing name replaces it rather than adding a second."""
    storage.save_history_file("evaluation_list_Fa25.csv", b"old")
    storage.save_history_file("evaluation_list_Fa25.csv", b"new-data")
    files = storage.list_history_files()
    assert len(files) == 1
    assert files[0].size_bytes == len(b"new-data")


def test_history_filename_is_sanitized_to_a_single_segment():
    """Directory parts in an uploaded filename are stripped so files can't land outside history/."""
    storage.save_history_file("../../etc/evaluation_list_Fa25.csv", b"x")
    files = storage.list_history_files()
    assert len(files) == 1
    assert files[0].name == "evaluation_list_Fa25.csv"


def test_delete_history_file_ignores_directory_parts():
    """Deleting with a path-like name only ever targets a file inside history/."""
    storage.save_history_file("evaluation_list_Fa25.csv", b"x")
    assert storage.delete_history_file("../evaluation_list_Fa25.csv") is True
    assert storage.list_history_files() == []


def test_history_paths_are_sorted_by_name():
    """get_history_paths returns files in filename order for a stable merge in POST /run."""
    storage.save_history_file("b.csv", b"1")
    storage.save_history_file("a.csv", b"2")
    assert [p.name for p in storage.get_history_paths()] == ["a.csv", "b.csv"]


def test_save_retries_when_windows_reports_the_file_locked(monkeypatch):
    """Regression: a transient "Access is denied" on the rename (antivirus/OneDrive lock) is retried, not surfaced."""
    storage.save_nat_sci_core(b"one")
    calls = _flaky_replace(monkeypatch, failures=2)

    storage.save_nat_sci_core(b"two-longer")

    # At least 3: the real rename on this machine can itself hit a genuine
    # transient lock (antivirus), which the same retry absorbs.
    assert len(calls) >= 3
    assert storage.get_nat_sci_core_path().read_bytes() == b"two-longer"
    assert _leftover_temp_files() == []


def test_save_gives_up_after_repeated_lock_errors_and_cleans_up(monkeypatch):
    """A lock that never clears raises PermissionError, keeps the old file, and leaves no temp file behind."""
    storage.save_nat_sci_core(b"original")
    calls = _flaky_replace(monkeypatch, failures=100)

    with pytest.raises(PermissionError):
        storage.save_nat_sci_core(b"never-lands")

    assert len(calls) == storage.REPLACE_ATTEMPTS
    assert storage.get_nat_sci_core_path().read_bytes() == b"original"
    assert _leftover_temp_files() == []
