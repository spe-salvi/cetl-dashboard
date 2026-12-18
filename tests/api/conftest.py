"""Shared fixtures for API-shell tests."""

from __future__ import annotations

import time

import pytest

from api.main import app
from elearning_shared.jobs import JobRegistry, JobStatus

_TERMINAL = {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}


@pytest.fixture(autouse=True)
def clear_dependency_overrides():
    """Ensure no test leaks a dependency override to the next."""
    yield
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def isolated_runtime_paths(tmp_path, monkeypatch):
    """Point the lifespan's cache and logs at tmp_path so tests never touch real data."""
    monkeypatch.setenv("CACHE_PATH", str(tmp_path / "test_cache.db"))
    monkeypatch.setenv("ACTIVITY_DB_PATH", str(tmp_path / "test_activity.db"))
    monkeypatch.setenv("PERMISSIONS_PATH", str(tmp_path / "test_permissions.json"))
    monkeypatch.delenv("DASHBOARD_ADMINS", raising=False)
    monkeypatch.delenv("DASHBOARD_AD_GROUP", raising=False)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))


@pytest.fixture(autouse=True)
def placeholder_canvas_settings(monkeypatch):
    """
    Give routes placeholder Canvas settings: some read them when building a
    job even though the tests stub out the Canvas work. The real .env is not
    loaded in tests (see the repo-root conftest.py), and these values never
    reach a real server. Tests about missing settings delete them themselves.
    """
    monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN", "test-token")
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")


def wait_for_job(registry: JobRegistry, job_id: str, timeout: float = 2.0) -> None:
    """
    Block until a submitted job reaches a terminal status.

    Jobs run as tasks on the TestClient's event loop (in its portal
    thread), so the test thread can't await them directly — awaiting from
    a second loop raises "future belongs to a different loop". Polling
    the status from the test thread sidesteps that. Requires the client
    to be used as a context manager (``with TestClient(app) as c``) so the
    loop stays alive between requests.
    """
    job = registry.get(job_id)
    assert job is not None, f"job {job_id} not registered"
    deadline = time.monotonic() + timeout
    while job.status not in _TERMINAL:
        if time.monotonic() > deadline:
            raise TimeoutError(f"job {job_id} still {job.status.value} after {timeout}s")
        time.sleep(0.01)
