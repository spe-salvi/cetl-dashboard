"""Tests for the ms_lti_report router — endpoint contracts, not scan logic."""

from __future__ import annotations

import asyncio
import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry, JobStatus


@pytest.fixture
def registry():
    """A fresh job registry per test, injected in place of the app's."""
    return JobRegistry()


def _stub_row():
    """One result row as the real orchestration would produce it."""
    return {"course_id": "THE-101-OL-A", "type_name": "OneNote Tab"}


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real scan with a fast stub that returns one row and records its inputs."""
    calls = []

    async def _stub(job, request_data, *, canvas):
        """Emit a start event and return a canned one-row result."""
        calls.append(request_data)
        job.emit("start", message="Listing courses...")
        await asyncio.sleep(0)
        return {
            "rows": [_stub_row()],
            "stats": {
                "env": request_data.get("env", "live"), "term_id": request_data.get("term_id"),
                "courses_found": 1, "types_found": 1, "courses_with_matches": 1,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    _stub.calls = calls
    monkeypatch.setattr("tools.ms_lti_report.routes.run_ms_lti_report", _stub)
    return _stub


@pytest.fixture
def hanging_work(monkeypatch):
    """Replace the real scan with one that never finishes on its own, for in-progress tests."""
    async def hang(job, request_data, *, canvas):
        """Sleep long enough that the job is still running when the test checks it."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.ms_lti_report.routes.run_ms_lti_report", hang)
    return hang


@pytest.fixture
def client(registry):
    """A TestClient with lifespan running, wired to the test registry and a dummy Canvas client."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, registry, body=None):
    """POST a scan, wait for it to finish, and return its job id."""
    job_id = client.post("/api/ms_lti_report", json=body or {"term_id": 101}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A body with just term_id is accepted with 202 and a job id."""
        response = client.post("/api/ms_lti_report", json={"term_id": 101})
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_request_fields_passed_to_orchestration(self, client, stub_work, registry):
        """The validated body, with defaults filled in, reaches the scan function."""
        _start(client, registry, {"term_id": 101, "account_id": 5, "concurrency": 3})
        assert stub_work.calls == [
            {"account_id": 5, "env": "live", "term_id": 101, "concurrency": 3},
        ]

    def test_missing_term_id_returns_422(self, client, stub_work):
        """term_id is required."""
        response = client.post("/api/ms_lti_report", json={})
        assert response.status_code == 422

    def test_non_numeric_term_id_returns_422(self, client, stub_work):
        """A term_id that isn't an integer is rejected."""
        response = client.post("/api/ms_lti_report", json={"term_id": "fall"})
        assert response.status_code == 422

    def test_invalid_env_returns_422(self, client, stub_work):
        """Only live and beta are accepted for env."""
        response = client.post("/api/ms_lti_report", json={"term_id": 101, "env": "staging"})
        assert response.status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 100 is rejected."""
        response = client.post("/api/ms_lti_report", json={"term_id": 101, "concurrency": 999})
        assert response.status_code == 422

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post("/api/ms_lti_report", json={"term_id": 101, "concurrency": 0})
        assert response.status_code == 422

    def test_beta_env_accepted(self, client, stub_work):
        """env=beta is a valid choice."""
        response = client.post("/api/ms_lti_report", json={"term_id": 101, "env": "beta"})
        assert response.status_code == 202


class TestConfig:
    def test_reports_beta_configured(self, client, monkeypatch):
        """With both beta env vars set, the config endpoint reports beta as available."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "tok")
        response = client.get("/api/ms_lti_report/config")
        assert response.status_code == 200
        assert response.json()["beta_configured"] is True

    def test_reports_beta_not_configured(self, client, monkeypatch):
        """With no beta env vars, the config endpoint reports beta as unavailable."""
        monkeypatch.delenv("CANVAS_BASE_URL_BETA", raising=False)
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        response = client.get("/api/ms_lti_report/config")
        assert response.status_code == 200
        assert response.json()["beta_configured"] is False

    def test_url_without_token_is_not_configured(self, client, monkeypatch):
        """Beta needs both the URL and the token; the URL alone isn't enough."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        assert client.get("/api/ms_lti_report/config").json() == {"beta_configured": False}


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/ms_lti_report/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with a row_count."""
        job_id = _start(client, registry)

        response = client.get(f"/api/ms_lti_report/{job_id}")
        result = response.json()["result"]
        assert "rows" not in result
        assert result["row_count"] == 1

    def test_snapshot_includes_status_and_stats(self, client, stub_work, registry):
        """A finished job's snapshot reports succeeded status and passes stats through."""
        job_id = _start(client, registry)
        body = client.get(f"/api/ms_lti_report/{job_id}").json()
        assert body["status"] == JobStatus.SUCCEEDED.value
        assert body["result"]["stats"]["courses_found"] == 1


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job's rows come back as JSON."""
        job_id = _start(client, registry)

        response = client.get(f"/api/ms_lti_report/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [_stub_row()]

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job id are a 404."""
        assert client.get("/api/ms_lti_report/no-such-id/rows").status_code == 404

    def test_incomplete_returns_409(self, client, registry, hanging_work):
        """Rows for a still-running job are a 409."""
        job_id = client.post("/api/ms_lti_report", json={"term_id": 101}).json()["job_id"]
        try:
            response = client.get(f"/api/ms_lti_report/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """Rows for a job that failed are a 409 naming the failed status."""
        async def boom(job, request_data, *, canvas):
            """Fail the scan immediately."""
            raise RuntimeError("Canvas down")

        monkeypatch.setattr("tools.ms_lti_report.routes.run_ms_lti_report", boom)
        job_id = _start(client, registry)
        response = client.get(f"/api/ms_lti_report/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job id is a 404."""
        response = client.delete("/api/ms_lti_report/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start(client, registry)
        response = client.delete(f"/api/ms_lti_report/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, hanging_work):
        """Cancelling a running job returns 200 and the job ends CANCELLED."""
        job_id = client.post("/api/ms_lti_report", json={"term_id": 101}).json()["job_id"]
        response = client.delete(f"/api/ms_lti_report/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE data frames ending with a result event that carries the payload under "result"."""
        job_id = client.post("/api/ms_lti_report", json={"term_id": 101}).json()["job_id"]

        with client.stream("GET", f"/api/ms_lti_report/{job_id}/stream") as r:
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
        assert events[-1]["data"]["result"]["stats"]["types_found"] == 1

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job id is a 404."""
        assert client.get("/api/ms_lti_report/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the job."""
        job_id = _start(client, registry)

        response = client.get(f"/api/ms_lti_report/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f"ms_lti_report_{job_id[:8]}.xlsx" in cd

    def test_xlsx_sheet_headers_and_rows(self, client, stub_work, registry):
        """The workbook has one "MS LTI Usage" sheet with sis_course_id/type_name headers and the row data."""
        job_id = _start(client, registry)
        response = client.get(f"/api/ms_lti_report/{job_id}/download")

        wb = load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["MS LTI Usage"]
        values = list(wb["MS LTI Usage"].iter_rows(values_only=True))
        assert values == [("sis_course_id", "type_name"), ("THE-101-OL-A", "OneNote Tab")]

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no matches still downloads a workbook containing just the header row."""
        async def empty_stub(job, request_data, *, canvas):
            """Return a result with no rows."""
            return {
                "rows": [], "stats": {
                    "env": "live", "term_id": 101, "courses_found": 0,
                    "types_found": 0, "courses_with_matches": 0,
                }, "metrics": {},
            }

        monkeypatch.setattr("tools.ms_lti_report.routes.run_ms_lti_report", empty_stub)

        job_id = _start(client, registry)

        response = client.get(f"/api/ms_lti_report/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        values = list(load_workbook(io.BytesIO(response.content)).active.iter_rows(values_only=True))
        assert values == [("sis_course_id", "type_name")]

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job id is a 404."""
        assert client.get("/api/ms_lti_report/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, registry, hanging_work):
        """Downloading a still-running job is a 409."""
        job_id = client.post("/api/ms_lti_report", json={"term_id": 101}).json()["job_id"]
        try:
            assert client.get(f"/api/ms_lti_report/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()
