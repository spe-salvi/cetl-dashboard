"""Tests for the download_course_content router — endpoint contracts, not export logic (covered in tools/download_course_content/tests/unit)."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry

from tools.download_course_content import orchestration, workspaces
from tools.download_course_content.models import Course, ExportResult

BASE = "/api/download_course_content"
ROUTE_RUN = "tools.download_course_content.routes.run_download_course_content"


@pytest.fixture
def registry():
    """A fresh in-memory job registry per test."""
    return JobRegistry()


@pytest.fixture(autouse=True)
def empty_workspaces(monkeypatch):
    """Isolate the server-side archive-folder registry between tests."""
    monkeypatch.setattr(workspaces, "_WORKSPACES", {})


@pytest.fixture
def client(registry):
    """A TestClient (with lifespan) wired to the test registry and a dummy Canvas client."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _result(**overrides) -> dict:
    """A run result in the shape the real orchestrator returns, with optional overrides."""
    base = {
        "term_id": 118, "total_courses": 1, "succeeded": 1, "failed": 0,
        "courses": [{
            "course_id": 101, "course_code": "BUS-601", "course_name": "Business Ethics",
            "succeeded": True, "error": None,
        }],
        "has_archive": True, "archive_filename": "canvas_course_backups.zip",
    }
    base.update(overrides)
    return base


def _fake_run_with_archive(job_dir, content=b"fake zip bytes"):
    """A fake orchestrator that writes an archive into ``job_dir`` and registers it, like the real one."""

    async def fake_run(job, term_id, *, canvas, account_id):
        """Write the archive and return a successful result."""
        job_dir.mkdir(exist_ok=True)
        (job_dir / "canvas_course_backups.zip").write_bytes(content)
        workspaces.register(job.id, job_dir)
        return _result()

    return fake_run


def _start(client, registry, body=None) -> str:
    """POST a run, wait for it to finish, and return its job id."""
    response = client.post(BASE, json=body or {})
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestStartRun:
    def test_valid_start_returns_job_id_and_passes_term(self, client, monkeypatch, registry):
        """POST returns 202 with a job id, and the term_id reaches the orchestrator."""
        seen = {}

        async def fake_run(job, term_id, *, canvas, account_id):
            """Record the term and finish with an empty run."""
            seen["term_id"] = term_id
            job.emit("start", message="go")
            await asyncio.sleep(0)
            return _result(total_courses=0, succeeded=0, courses=[], has_archive=False, archive_filename=None)

        monkeypatch.setattr(ROUTE_RUN, fake_run)

        job_id = _start(client, registry, {"term_id": 118})

        assert seen["term_id"] == 118
        snap = client.get(f"{BASE}/{job_id}").json()
        assert snap["status"] == "succeeded"
        assert snap["result"]["total_courses"] == 0

    def test_term_id_is_optional(self, client, monkeypatch, registry):
        """An empty body is valid; the orchestrator gets term_id=None and applies CANVAS_TERM_ID."""
        seen = {}

        async def fake_run(job, term_id, *, canvas, account_id):
            """Record the term."""
            seen["term_id"] = term_id
            return _result()

        monkeypatch.setattr(ROUTE_RUN, fake_run)
        _start(client, registry)
        assert seen["term_id"] is None

    def test_non_integer_term_id_returns_422(self, client):
        """A term_id that isn't a number is rejected before any job starts."""
        response = client.post(BASE, json={"term_id": "fall"})
        assert response.status_code == 422

    def test_failed_run_shows_error_in_snapshot(self, client, monkeypatch, registry):
        """An orchestrator exception marks the job failed with its message."""

        async def fake_run(job, term_id, *, canvas, account_id):
            """Fail like a missing term would."""
            raise ValueError("No term_id was given and CANVAS_TERM_ID is not set")

        monkeypatch.setattr(ROUTE_RUN, fake_run)
        job_id = _start(client, registry)

        snap = client.get(f"{BASE}/{job_id}").json()
        assert snap["status"] == "failed"
        assert "CANVAS_TERM_ID" in snap["error"]


class TestNotFound:
    @pytest.mark.parametrize("method,suffix", [
        ("get", ""), ("get", "/stream"), ("get", "/courses"), ("get", "/download"), ("delete", ""),
    ])
    def test_unknown_job_returns_404(self, client, method, suffix):
        """Every per-job endpoint answers 404 for an id it has never seen."""
        response = getattr(client, method)(f"{BASE}/no-such-id{suffix}")
        assert response.status_code == 404


class TestRealPipelineThroughRoutes:
    def test_no_server_paths_in_snapshot_or_stream(self, client, monkeypatch, registry, tmp_path):
        """Regression: neither GET /{id} nor the SSE result event exposes the temp folder or archive path."""
        monkeypatch.setenv("ZIP_PASSWORD", "pw")
        temp_parent = tmp_path / "jobs"
        temp_parent.mkdir()
        monkeypatch.setattr(orchestration.paths, "temp_dir", lambda: temp_parent)

        async def fake_get_courses(canvas, account_id, term_id):
            """One course in the term."""
            return [Course(id=1, name="A", course_code="A1")]

        async def fake_export_one(canvas, course, tmp_dir, sem, poll, timeout, on_status=None):
            """Pretend the course downloaded."""
            dest = tmp_dir / "A1.imscc"
            dest.write_bytes(b"x")
            return ExportResult(course=course, path=dest)

        monkeypatch.setattr(orchestration.canvas_ops, "get_courses", fake_get_courses)
        monkeypatch.setattr(orchestration.service, "export_one", fake_export_one)

        job_id = client.post(BASE, json={"term_id": 1}).json()["job_id"]
        with client.stream("GET", f"{BASE}/{job_id}/stream") as resp:
            body = "".join(resp.iter_text())
        snap_text = client.get(f"{BASE}/{job_id}").text

        events = [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]
        result_event = next(e for e in events if e["type"] == "result")
        assert result_event["data"]["result"]["has_archive"] is True
        for text in (body, snap_text):
            assert "dcc_" not in text
            assert str(temp_parent).replace("\\", "\\\\") not in text
            assert "job_dir" not in text and "archive_path" not in text


class TestCoursesAndDownload:
    def test_courses_and_download_after_completion(self, client, monkeypatch, registry, tmp_path):
        """A finished run serves its course rows, then streams the zip and deletes its temp folder."""
        job_dir = tmp_path / "dcc_job"
        monkeypatch.setattr(ROUTE_RUN, _fake_run_with_archive(job_dir))
        job_id = _start(client, registry)

        courses_resp = client.get(f"{BASE}/{job_id}/courses")
        assert courses_resp.status_code == 200
        assert courses_resp.json()[0]["course_code"] == "BUS-601"

        download_resp = client.get(f"{BASE}/{job_id}/download")
        assert download_resp.status_code == 200
        assert download_resp.headers["content-type"] == "application/zip"
        assert download_resp.content == b"fake zip bytes"
        assert 'filename="canvas_course_backups.zip"' in download_resp.headers["content-disposition"]
        assert download_resp.headers["content-disposition"].startswith("attachment")

        assert not job_dir.exists()

    def test_second_download_returns_410(self, client, monkeypatch, registry, tmp_path):
        """The archive is deleted after the first download, so a repeat gets 410 Gone."""
        monkeypatch.setattr(ROUTE_RUN, _fake_run_with_archive(tmp_path / "dcc_job"))
        job_id = _start(client, registry)

        assert client.get(f"{BASE}/{job_id}/download").status_code == 200
        assert client.get(f"{BASE}/{job_id}/download").status_code == 410

    def test_download_without_success_returns_409(self, client, monkeypatch, registry):
        """A run where no course succeeded has no archive to download."""

        async def fake_run_no_success(job, term_id, *, canvas, account_id):
            """Every course failed."""
            return _result(succeeded=0, failed=1, has_archive=False, archive_filename=None)

        monkeypatch.setattr(ROUTE_RUN, fake_run_no_success)
        job_id = _start(client, registry)

        response = client.get(f"{BASE}/{job_id}/download")
        assert response.status_code == 409

    def test_course_rows_tolerate_failed_course_with_error(self, client, monkeypatch, registry):
        """A failed course row comes back with succeeded False and its error text."""
        rows = [{
            "course_id": 7, "course_code": "course_7", "course_name": "X",
            "succeeded": False, "error": "Export did not complete within 1800s",
        }]

        async def fake_run(job, term_id, *, canvas, account_id):
            """One failed course."""
            return _result(courses=rows, succeeded=0, failed=1, has_archive=False, archive_filename=None)

        monkeypatch.setattr(ROUTE_RUN, fake_run)
        job_id = _start(client, registry)

        assert client.get(f"{BASE}/{job_id}/courses").json() == rows


class TestRunningAndCancel:
    def test_results_endpoints_return_409_while_running_then_cancel(self, client, monkeypatch, registry):
        """/courses and /download are 409 mid-run; DELETE cancels the job."""
        started = {}

        async def hanging_run(job, term_id, *, canvas, account_id):
            """Run until cancelled."""
            started["yes"] = True
            await asyncio.Event().wait()

        monkeypatch.setattr(ROUTE_RUN, hanging_run)
        job_id = client.post(BASE, json={}).json()["job_id"]

        assert client.get(f"{BASE}/{job_id}/courses").status_code == 409
        assert client.get(f"{BASE}/{job_id}/download").status_code == 409

        response = client.delete(f"{BASE}/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert client.get(f"{BASE}/{job_id}").json()["status"] == "cancelled"

    def test_delete_finished_job_discards_its_archive(self, client, monkeypatch, registry, tmp_path):
        """DELETE on a finished run removes its archive folder, after which download is 410."""
        job_dir = tmp_path / "dcc_job"
        monkeypatch.setattr(ROUTE_RUN, _fake_run_with_archive(job_dir))
        job_id = _start(client, registry)
        assert job_dir.exists()

        response = client.delete(f"{BASE}/{job_id}")

        assert response.status_code == 200
        assert not job_dir.exists()
        assert client.get(f"{BASE}/{job_id}/download").status_code == 410
