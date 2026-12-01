"""Shared fixtures for gk_student_activity's tests."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def parents_data_dir(tmp_path, monkeypatch):
    """Keep the stored parent email file in a per-test temp folder, never the real data folder."""
    monkeypatch.setattr("tools.gk_student_activity.parents.DATA_DIR", tmp_path / "gk_student_activity")
    return tmp_path / "gk_student_activity"
