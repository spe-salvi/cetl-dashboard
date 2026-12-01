"""Tests for the gradebook_export router — endpoint contracts, not export logic."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry, JobStatus

ROUTE_FN = "tools.gradebook_export.routes.run_gradebook_export"


@pytest.fixture
def registry():
    """A fresh job registry per test, injected in place of the app's own."""
    return JobRegistry()


@pytest.fixture
def job_dir(tmp_path):
    """A stand-in for the run's temp working directory, holding a fake archive."""
    d = tmp_path / "ge_job"
    d.mkdir()
    (d / "gradebooks.zip").write_bytes(b"PK\x03\x04fake zip bytes")
    return d


@pytest.fixture
def stub_work(monkeypatch, job_dir):
    """Replace the real export with a stub that 'succeeds' for one course and points at the fake archive."""
    async def _stub(job, request_data, *, account_id, base_url, api_token, archive_password):
        """Emit a start event and return a one-course successful result."""
        job.emit("start", message="Fetching courses...")
        await asyncio.sleep(0)
        return {
            "term_id": request_data.get("term_id"),
            "total_courses": 1,
            "succeeded": 1,
            "failed": 0,
            "courses": [
                {"course_id": 1, "course_code": "BUS-601", "course_name": "Business Ethics",
                 "succeeded": True, "error": None},
            ],
            "archive_path": str(job_dir / "gradebooks.zip"),
            "job_dir": str(job_dir),
        }

    monkeypatch.setattr(ROUTE_FN, _stub)
    return _stub


@pytest.fixture
def hang_work(monkeypatch):
    """Replace the real export with one that never finishes on its own, so the job stays running."""
    async def _hang(job, request_data, *, account_id, base_url, api_token, archive_password):
        """Sleep long enough that the test always sees the job still running."""
        await asyncio.sleep(30)
        return {}

    monkeypatch.setattr(ROUTE_FN, _hang)
    return _hang


@pytest.fixture
def client(registry):
    """A TestClient kept open for the whole test so submitted jobs keep running on its event loop."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, **body) -> str:
    """POST a run (with a password unless one is given) and return its job id."""
    body.setdefault("archive_password", "pw")
    response = client.post("/api/gradebook_export", json=body)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def _wait_until_running(registry, job_id, timeout=2.0):
    """Poll until the job has left PENDING, so a cancel reaches a live task."""
    job = registry.get(job_id)
    deadline = time.monotonic() + timeout
    while job.status == JobStatus.PENDING and time.monotonic() < deadline:
        time.sleep(0.01)


class TestConfig:
    def test_reports_auto_login_available(self, client, monkeypatch):
        """/config reports True when all three backdoor login variables are set."""
        monkeypatch.setenv("CANVAS_BACKDOOR_URL", "https://x/login")
        monkeypatch.setenv("CANVAS_ADMIN_USERNAME", "u")
        monkeypatch.setenv("CANVAS_ADMIN_PASSWORD", "p")
        response = client.get("/api/gradebook_export/config")
        assert response.status_code == 200
        assert response.json() == {"auto_login_available": True}

    def test_reports_auto_login_unavailable(self, client, monkeypatch):
        """/config reports False when the backdoor URL is missing."""
        monkeypatch.delenv("CANVAS_BACKDOOR_URL", raising=False)
        response = client.get("/api/gradebook_export/config")
        assert response.status_code == 200
        assert response.json() == {"auto_login_available": False}


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A term id plus password starts a job and returns its id with 202."""
        response = client.post("/api/gradebook_export", json={"term_id": 118, "archive_password": "pw"})
        assert response.status_code == 202
        assert "job_id" in response.json()

    def test_only_password_accepted(self, client, stub_work):
        """Everything but the password is optional (term falls back to .env / all terms)."""
        response = client.post("/api/gradebook_export", json={"archive_password": "pw"})
        assert response.status_code == 202

    @pytest.mark.parametrize("body", [{}, {"archive_password": ""}])
    def test_missing_password_rejected(self, client, stub_work, body):
        """A missing or empty archive password is a 422."""
        response = client.post("/api/gradebook_export", json=body)
        assert response.status_code == 422

    @pytest.mark.parametrize("body", [
        {"term_id": "fall", "archive_password": "pw"},
        {"stop_on_error": "sometimes", "archive_password": "pw"},
    ])
    def test_wrongly_typed_fields_rejected(self, client, stub_work, body):
        """A non-integer term id or non-boolean stop_on_error is a 422."""
        response = client.post("/api/gradebook_export", json=body)
        assert response.status_code == 422

    def test_password_passed_separately_not_in_request_data(self, client, monkeypatch, registry):
        """The archive password reaches the pipeline as its own argument and never appears in request_data or the snapshot."""
        seen = {}

        async def _capture(job, request_data, *, account_id, base_url, api_token, archive_password):
            """Record what the route passed to the pipeline."""
            seen.update(request_data=request_data, archive_password=archive_password)
            return {"courses": [], "archive_path": None, "job_dir": None}

        monkeypatch.setattr(ROUTE_FN, _capture)
        job_id = _start(client, term_id=118, archive_password="s3cret")
        wait_for_job(registry, job_id)
        snap = client.get(f"/api/gradebook_export/{job_id}").json()

        assert snap["status"] == "succeeded"
        assert seen["archive_password"] == "s3cret"
        assert "archive_password" not in seen["request_data"]
        assert seen["request_data"]["term_id"] == 118
        assert "s3cret" not in json.dumps(snap)


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/gradebook_export/no-such-id")
        assert response.status_code == 404

    def test_job_dir_stripped_from_result(self, client, stub_work, registry):
        """The server's temp-dir path is removed from the snapshot's result; the rest is intact."""
        job_id = _start(client, term_id=118)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/gradebook_export/{job_id}")
        result = response.json()["result"]
        assert "job_dir" not in result
        assert result["succeeded"] == 1

    def test_stripping_does_not_touch_the_stored_result(self, client, stub_work, registry, job_dir):
        """Hiding job_dir from clients must not erase it from job.result, which cleanup relies on."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        client.get(f"/api/gradebook_export/{job_id}")
        assert registry.get(job_id).result["job_dir"] == str(job_dir)


class TestGetCourses:
    def test_completed_returns_courses(self, client, stub_work, registry):
        """A finished run's per-course rows come back as JSON."""
        job_id = _start(client, term_id=118)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/gradebook_export/{job_id}/courses")
        assert response.status_code == 200
        assert response.json() == [
            {"course_id": 1, "course_code": "BUS-601", "course_name": "Business Ethics",
             "succeeded": True, "error": None},
        ]

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Asking for a still-running job's courses is a 409 naming its status."""
        job_id = _start(client, term_id=118)
        try:
            response = client.get(f"/api/gradebook_export/{job_id}/courses")
            assert response.status_code == 409
            assert "not complete" in response.json()["detail"]
        finally:
            client.delete(f"/api/gradebook_export/{job_id}")

    def test_unknown_returns_404(self, client):
        """An unknown job id is a 404 for the courses endpoint too."""
        assert client.get("/api/gradebook_export/no-such-id/courses").status_code == 404

    def test_failed_job_returns_409(self, client, monkeypatch, registry):
        """A job that raised (e.g. login failed) has no courses to return: 409."""
        async def _boom(job, request_data, *, account_id, base_url, api_token, archive_password):
            """Fail the way a failed automatic login does."""
            raise ValueError("Automatic Canvas login failed: nope")

        monkeypatch.setattr(ROUTE_FN, _boom)
        job_id = _start(client)
        wait_for_job(registry, job_id)
        response = client.get(f"/api/gradebook_export/{job_id}/courses")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job id is a 404."""
        response = client.delete("/api/gradebook_export/no-such-id")
        assert response.status_code == 404

    def test_completed_job_cleans_up_and_returns_200(self, client, stub_work, registry, job_dir):
        """DELETE on a finished job is the way to discard an undownloaded archive: 200, and the temp dir is gone."""
        job_id = _start(client, term_id=118)
        wait_for_job(registry, job_id)
        assert job_dir.exists()

        response = client.delete(f"/api/gradebook_export/{job_id}")

        assert response.status_code == 200
        assert not job_dir.exists()
        assert registry.get(job_id).result["job_dir"] is None

    def test_running_job_is_cancelled(self, client, hang_work, registry):
        """DELETE on a running job cancels it."""
        job_id = _start(client)
        _wait_until_running(registry, job_id)

        response = client.delete(f"/api/gradebook_export/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED

    def test_download_after_delete_returns_410(self, client, stub_work, registry):
        """Once DELETE has cleaned up, the archive can no longer be downloaded."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        client.delete(f"/api/gradebook_export/{job_id}")
        assert client.get(f"/api/gradebook_export/{job_id}/download").status_code == 410


class TestSSEStream:
    def _events(self, client, job_id):
        """Read the job's SSE stream until the final result event and return the decoded events."""
        events = []
        with client.stream("GET", f"/api/gradebook_export/{job_id}/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            for line in r.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                events.append(json.loads(line[len("data:"):].strip()))
                if events[-1]["type"] in ("result", "error", "cancelled"):
                    break
        return events

    def test_stream_yields_events(self, client, stub_work):
        """The stream relays the pipeline's start event and ends with the result."""
        job_id = _start(client, term_id=118)
        types = [e["type"] for e in self._events(client, job_id)]
        assert "start" in types
        assert types[-1] == "result"

    def test_result_event_hides_job_dir(self, client, stub_work, registry, job_dir):
        """The streamed result omits the internal temp-dir path, like GET /{job_id}, without erasing it server-side."""
        job_id = _start(client)
        result = self._events(client, job_id)[-1]["data"]["result"]
        assert "job_dir" not in result
        assert result["succeeded"] == 1
        assert registry.get(job_id).result["job_dir"] == str(job_dir)

    def test_unknown_returns_404(self, client):
        """Streaming an unknown job id is a 404."""
        assert client.get("/api/gradebook_export/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_archive(self, client, stub_work, registry):
        """A finished run's archive downloads as an attachment zip."""
        job_id = _start(client, term_id=118)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/gradebook_export/{job_id}/download")
        assert response.status_code == 200
        assert response.content == b"PK\x03\x04fake zip bytes"
        assert response.headers["content-type"] == "application/zip"
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert 'filename="gradebooks.zip"' in cd

    def test_download_deletes_the_job_dir_afterwards(self, client, stub_work, registry, job_dir):
        """The archive is one-shot: once streamed, its temp dir is removed and a second download is 410."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        assert client.get(f"/api/gradebook_export/{job_id}/download").status_code == 200
        assert not job_dir.exists()
        assert client.get(f"/api/gradebook_export/{job_id}/download").status_code == 410

    def test_archive_missing_on_disk_returns_410(self, client, stub_work, registry, job_dir):
        """If the archive file vanished (e.g. process temp cleanup), the download is 410 Gone."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        (job_dir / "gradebooks.zip").unlink()
        assert client.get(f"/api/gradebook_export/{job_id}/download").status_code == 410

    def test_no_archive_returns_409(self, client, registry, monkeypatch):
        """A run where no course succeeded has no archive: 409 with an explanation."""
        async def empty_stub(job, request_data, *, account_id, base_url, api_token, archive_password):
            """Return a finished run in which the only course failed."""
            return {
                "term_id": 118, "total_courses": 1, "succeeded": 0, "failed": 1,
                "courses": [], "archive_path": None, "job_dir": None,
            }

        monkeypatch.setattr(ROUTE_FN, empty_stub)
        job_id = _start(client, term_id=118)
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.SUCCEEDED

        response = client.get(f"/api/gradebook_export/{job_id}/download")
        assert response.status_code == 409
        assert "No archive" in response.json()["detail"]

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Downloading while the run is still going is a 409."""
        job_id = _start(client)
        try:
            assert client.get(f"/api/gradebook_export/{job_id}/download").status_code == 409
        finally:
            client.delete(f"/api/gradebook_export/{job_id}")

    def test_unknown_returns_404(self, client):
        """Downloading an unknown job id is a 404."""
        assert client.get("/api/gradebook_export/no-such-id/download").status_code == 404
