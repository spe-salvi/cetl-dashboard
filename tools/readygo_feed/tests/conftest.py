"""Shared fixtures for readygo_feed's tests."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def run_history_dir(tmp_path, monkeypatch):
    """Keep every test's saved runs in its own temp folder, never the real data folder."""
    path = tmp_path / "readygo_data"
    monkeypatch.setenv("READYGO_DATA_PATH", str(path))
    return path / "runs"
