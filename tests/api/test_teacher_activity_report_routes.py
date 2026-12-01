"""Tests for the teacher_activity_report router — endpoint contracts, not report logic."""

from __future__ import annotations

import asyncio
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry, JobStatus

ROUTE_TARGET = "tools.teacher_activity_report.routes.run_teacher_activity_report"
REPORT_HEADERS = [
    "SIS Course ID", "Course Name", "Teacher Name", "Student Name", "Current Score",
    "Last Student Interaction", "Ungraded Assignments",
    "Professor Comment Count", "Last Professor Comment", "Last Commented Assignment",
]


@pytest.fixture
def registry():
    """A fresh job registry per test, injected in place of the app's."""
    return JobRegistry()


def _stub_row():
    """One finished report row in the shape the real pipeline returns."""
    return {
        "SIS Course ID": "THE-101-OL-A", "Course Name": "Intro Theology", "Teacher Name": "Smith, J",
        "Student Name": "Doe, Jane", "Current Score": "92",
        "Last Student Interaction": "2026-05-01", "Ungraded Assignments": "1",
        "Professor Comment Count": 2, "Last Professor Comment": "2026-05-01 00:00 UTC",
        "Last Commented Assignment": "HW1",
    }


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the orchestration with a fast fake that returns one row; records the request it got."""
    seen = {}

    async def _stub(job, request_data):
        """Fake run: emit a start event and return one row with stats."""
        seen["request_data"] = request_data
        job.emit("start", message="Resolving courses...")
        await asyncio.sleep(0)
        return {
            "rows": [_stub_row()],
            "stats": {
                "term_id": request_data.get("term_id"), "env": request_data.get("env", "live"),
                "search_term": "-OL-", "row_count": 1, "course_count": 1, "teacher_count": 1,
                "warning_count": 0,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr(ROUTE_TARGET, _stub)
    return seen


@pytest.fixture
def hanging_work(monkeypatch):
    """Replace the orchestration with one that runs until cancelled, for in-progress tests."""
    async def hang(job, request_data):
        """Fake run that never finishes on its own."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr(ROUTE_TARGET, hang)


@pytest.fixture
def client(registry):
    """A TestClient with the lifespan running, so jobs keep their event loop between requests."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, body=None) -> str:
    """POST a run and return its job id."""
    response = client.post("/api/teacher_activity_report", json=body or {"term_id": 1})
    assert response.status_code == 202
    return response.json()["job_id"]


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A request with just a term id is accepted with a job id."""
        response = client.post("/api/teacher_activity_report", json={"term_id": 1})
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_request_fields_reach_the_job(self, client, stub_work, registry):
        """Optional overrides from the form are passed through to the orchestration unchanged."""
        job_id = _start(client, {"term_id": 5, "account_id": 3, "search_term": "-ONLINE-",
                                 "max_workers": 4, "comment_workers": 2})
        wait_for_job(registry, job_id)
        sent = stub_work["request_data"]
        assert sent["term_id"] == 5
        assert sent["account_id"] == 3
        assert sent["search_term"] == "-ONLINE-"
        assert (sent["max_workers"], sent["comment_workers"]) == (4, 2)
        assert sent["env"] == "live"

    def test_missing_term_id_returns_422(self, client, stub_work):
        """term_id is required."""
        response = client.post("/api/teacher_activity_report", json={})
        assert response.status_code == 422

    def test_non_numeric_term_id_returns_422(self, client, stub_work):
        """A term id that isn't a number is rejected."""
        response = client.post("/api/teacher_activity_report", json={"term_id": "fall"})
        assert response.status_code == 422

    def test_invalid_env_returns_422(self, client, stub_work):
        """Only 'live' and 'beta' are valid env values."""
        response = client.post("/api/teacher_activity_report", json={"term_id": 1, "env": "staging"})
        assert response.status_code == 422

    def test_worker_counts_out_of_range_return_422(self, client, stub_work):
        """max_workers above 50 is rejected."""
        response = client.post("/api/teacher_activity_report", json={"term_id": 1, "max_workers": 999})
        assert response.status_code == 422

    def test_comment_workers_zero_returns_422(self, client, stub_work):
        """comment_workers must be at least 1."""
        response = client.post("/api/teacher_activity_report", json={"term_id": 1, "comment_workers": 0})
        assert response.status_code == 422

    def test_beta_env_accepted(self, client, stub_work):
        """env='beta' passes validation (the run itself refuses it with a clear error)."""
        response = client.post("/api/teacher_activity_report", json={"term_id": 1, "env": "beta"})
        assert response.status_code == 202


class TestConfig:
    def test_reports_auto_login_available(self, client, monkeypatch):
        """With the backdoor login settings present, /config says auto login is available."""
        monkeypatch.setenv("CANVAS_BACKDOOR_URL", "https://x/login")
        monkeypatch.setenv("CANVAS_ADMIN_USERNAME", "u")
        monkeypatch.setenv("CANVAS_ADMIN_PASSWORD", "p")
        response = client.get("/api/teacher_activity_report/config")
        assert response.status_code == 200
        assert response.json() == {"auto_login_available": True}

    def test_reports_auto_login_unavailable(self, client, monkeypatch):
        """Without CANVAS_BACKDOOR_URL, /config says auto login is unavailable."""
        monkeypatch.delenv("CANVAS_BACKDOOR_URL", raising=False)
        response = client.get("/api/teacher_activity_report/config")
        assert response.status_code == 200
        assert response.json() == {"auto_login_available": False}


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/teacher_activity_report/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The status snapshot replaces the row list with row_count and keeps the stats."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/teacher_activity_report/{job_id}")
        body = response.json()
        assert body["status"] == "succeeded"
        result = body["result"]
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["row_count"] == 1

    def test_failed_job_reports_error(self, client, registry, monkeypatch):
        """A job whose run raised shows status failed and the error message."""
        async def boom(job, request_data):
            """Fake run that fails like a missing-login-config run."""
            raise ValueError("This report needs to log in to Canvas itself")
        monkeypatch.setattr(ROUTE_TARGET, boom)
        job_id = _start(client)
        wait_for_job(registry, job_id)
        body = client.get(f"/api/teacher_activity_report/{job_id}").json()
        assert body["status"] == "failed"
        assert "log in to Canvas" in body["error"]


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job's rows come back as a JSON list."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/teacher_activity_report/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [_stub_row()]

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job is a 404."""
        assert client.get("/api/teacher_activity_report/nope/rows").status_code == 404

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Rows for a still-running job is a 409."""
        job_id = _start(client)
        try:
            response = client.get(f"/api/teacher_activity_report/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete("/api/teacher_activity_report/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        response = client.delete(f"/api/teacher_activity_report/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, hanging_work, registry):
        """Cancelling a running job returns 200 and the job ends CANCELLED."""
        job_id = _start(client)
        response = client.delete(f"/api/teacher_activity_report/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE data frames ending with a result event that carries the stats under `result`."""
        job_id = _start(client)

        with client.stream("GET", f"/api/teacher_activity_report/{job_id}/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            events = []
            for line in r.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                events.append(json.loads(line[len("data:"):].strip()))
                if events[-1]["type"] == "result":
                    break

        types = [e["type"] for e in events]
        assert "start" in types
        assert types[-1] == "result"
        assert events[-1]["data"]["result"]["stats"]["row_count"] == 1

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        assert client.get("/api/teacher_activity_report/nope/stream").status_code == 404


def _open_sheet(content: bytes):
    """Open a downloaded xlsx and return its only worksheet."""
    workbook = openpyxl.load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == ["Teacher Activity"]
    return workbook["Teacher Activity"]


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the job."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/teacher_activity_report/{job_id}/download")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        cd = response.headers.get("content-disposition", "")
        assert cd == f'attachment; filename="teacher_activity_report_{job_id[:8]}.xlsx"'

    def test_xlsx_has_headers_and_row_values(self, client, stub_work, registry):
        """The sheet has the report headers in order and the row's values beneath them."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        sheet = _open_sheet(client.get(f"/api/teacher_activity_report/{job_id}/download").content)
        rows = list(sheet.iter_rows(values_only=True))
        assert list(rows[0]) == REPORT_HEADERS
        assert len(rows) == 2
        record = dict(zip(REPORT_HEADERS, rows[1]))
        assert record["Teacher Name"] == "Smith, J"
        assert record["Professor Comment Count"] == 2
        assert record["Last Commented Assignment"] == "HW1"

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no rows still downloads a valid workbook with just the header row."""
        async def empty_stub(job, request_data):
            """Fake run that produces no rows."""
            return {
                "rows": [], "stats": {
                    "term_id": 1, "env": "live", "search_term": "-OL-",
                    "row_count": 0, "course_count": 0, "teacher_count": 0, "warning_count": 0,
                }, "metrics": {},
            }

        monkeypatch.setattr(ROUTE_TARGET, empty_stub)
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"/api/teacher_activity_report/{job_id}/download")
        assert response.status_code == 200
        rows = list(_open_sheet(response.content).iter_rows(values_only=True))
        assert rows == [tuple(REPORT_HEADERS)]

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        assert client.get("/api/teacher_activity_report/nope/download").status_code == 404

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Downloading a still-running job is a 409."""
        job_id = _start(client)
        try:
            assert client.get(f"/api/teacher_activity_report/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()
