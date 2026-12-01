"""Tests for the /health endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import app


class TestHealth:
    def test_returns_200(self):
        """/health answers 200 even without the lifespan running."""
        # No lifespan needed — /health has no dependencies.
        client = TestClient(app)
        response = client.get("/health")
        assert response.status_code == 200

    def test_returns_ok_payload(self):
        """/health returns exactly {"status": "ok"}."""
        client = TestClient(app)
        response = client.get("/health")
        assert response.json() == {"status": "ok"}


class TestHealthJobs:
    def test_no_registry_reports_nothing_active(self):
        """Without the lifespan there is no registry: nothing active, nothing finished."""
        client = TestClient(app)
        response = client.get("/health/jobs")
        assert response.status_code == 200
        assert response.json() == {"active": 0, "last_finished_at": None}

    def test_counts_running_jobs_and_latest_finish(self):
        """A blocked job counts as active; a finished one sets last_finished_at."""
        import asyncio
        import time

        from elearning_shared.jobs import JobStatus

        from tests.api.conftest import wait_for_job

        with TestClient(app) as client:
            registry = app.state.jobs
            release = asyncio.Event()

            async def quick(job):
                return "done"

            async def blocked(job):
                await release.wait()

            done = client.portal.call(lambda: _submit(registry, quick))
            wait_for_job(registry, done.id)
            running = client.portal.call(lambda: _submit(registry, blocked))
            deadline = time.monotonic() + 2
            while running.status is not JobStatus.RUNNING:
                assert time.monotonic() < deadline, "job never started"
                time.sleep(0.01)

            body = client.get("/health/jobs").json()
            assert body["active"] == 1
            assert body["last_finished_at"] == done.finished_at.isoformat()

            client.portal.call(_set, release)
            wait_for_job(registry, running.id)
            assert client.get("/health/jobs").json()["active"] == 0


async def _submit(registry, work):
    return registry.submit(tool="test", work=work)


async def _set(event):
    event.set()
