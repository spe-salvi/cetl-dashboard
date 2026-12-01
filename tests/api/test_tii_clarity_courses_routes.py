"""Tests for the tii_clarity_courses router — endpoint contracts, not scan logic."""

from __future__ import annotations

import asyncio
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry, JobStatus

BASE = "/api/tii_clarity_courses"


@pytest.fixture
def registry():
    """A fresh in-memory job registry per test."""
    return JobRegistry()


def _stub_row():
    """One Writing Clarity row as the orchestrator would return it."""
    return {
        "assignment_id": 50, "course_id": "THE-101-OL-A",
        "assignment_name": "Essay 1", "clarity_type": "Writing Clarity",
    }


def _use_result(monkeypatch, rows, captured=None):
    """Replace the orchestrator with a stub that returns the given rows (and records its request)."""
    async def _stub(job, request_data, *, canvas):
        """Fake scan: emit a start event and return canned rows."""
        if captured is not None:
            captured.append(request_data)
        job.emit("start", message="Scanning terms...")
        await asyncio.sleep(0)
        return {
            "rows": rows,
            "stats": {
                "env": request_data.get("env", "live"), "terms": request_data.get("terms") or [101],
                "terms_scanned": 1, "terms_failed": [], "courses_found": 1,
                "courses_failed": [], "assignments_found": len(rows),
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.tii_clarity_courses.routes.run_tii_clarity_courses", _stub)
    return _stub


@pytest.fixture
def stub_work(monkeypatch):
    """Stub the orchestrator with a one-row successful result."""
    return _use_result(monkeypatch, [_stub_row()])


@pytest.fixture
def client(registry):
    """A TestClient (with lifespan) wired to the test registry and a dummy Canvas client."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start_and_wait(client, registry, body=None):
    """POST a scan, wait until it finishes, and return its job id."""
    job_id = client.post(BASE, json=body or {}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


@pytest.fixture
def hanging_job(client, registry, monkeypatch):
    """Start a scan that never finishes on its own; cancels it at teardown."""
    async def hang(job, request_data, *, canvas):
        """Fake scan that sleeps long enough to stay RUNNING for the test."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.tii_clarity_courses.routes.run_tii_clarity_courses", hang)
    job_id = client.post(BASE, json={}).json()["job_id"]
    yield job_id
    registry.get(job_id).cancel()


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """An empty body is valid: every field falls back to server config."""
        response = client.post(BASE, json={})
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_invalid_env_returns_422(self, client, stub_work):
        """Only live and beta are accepted for env."""
        response = client.post(BASE, json={"env": "staging"})
        assert response.status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 50 is rejected."""
        response = client.post(BASE, json={"concurrency": 999})
        assert response.status_code == 422

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post(BASE, json={"concurrency": 0})
        assert response.status_code == 422

    def test_non_integer_terms_returns_422(self, client, stub_work):
        """Term ids must be integers."""
        response = client.post(BASE, json={"terms": ["fall"]})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_non_positive_account_id_returns_422(self, client, stub_work):
        """An account id of 0 is rejected instead of silently using the default account."""
        response = client.post(BASE, json={"account_id": 0})
        assert response.status_code == 422

    def test_beta_env_accepted(self, client, stub_work):
        """env=beta is a valid choice."""
        response = client.post(BASE, json={"env": "beta"})
        assert response.status_code == 202

    def test_custom_terms_accepted(self, client, stub_work):
        """A list of integer term ids is accepted."""
        response = client.post(BASE, json={"terms": [111, 112]})
        assert response.status_code == 202

    def test_request_fields_reach_orchestrator(self, client, registry, monkeypatch):
        """The validated body is handed to the orchestrator unchanged, with defaults filled in."""
        captured = []
        _use_result(monkeypatch, [], captured)
        _start_and_wait(client, registry, {"terms": [111], "account_id": 7, "concurrency": 5})
        assert captured == [{"account_id": 7, "env": "live", "terms": [111], "concurrency": 5}]


class TestConfig:
    def test_reports_default_terms_and_beta_configured(self, client, monkeypatch):
        """With beta credentials set, /config reports beta as available."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "tok")
        response = client.get(f"{BASE}/config")
        assert response.status_code == 200
        body = response.json()
        assert isinstance(body["default_terms"], list)
        assert body["beta_configured"] is True

    def test_reports_beta_not_configured(self, client, monkeypatch):
        """Without beta credentials, /config reports beta as unavailable."""
        monkeypatch.delenv("CANVAS_BASE_URL_BETA", raising=False)
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        response = client.get(f"{BASE}/config")
        assert response.status_code == 200
        assert response.json()["beta_configured"] is False

    def test_reports_terms_from_env(self, client, monkeypatch):
        """default_terms reflects the TII_TERMS env var."""
        monkeypatch.setenv("TII_TERMS", "201,202")
        assert client.get(f"{BASE}/config").json()["default_terms"] == [201, 202]

    def test_half_configured_beta_is_not_configured(self, client, monkeypatch):
        """A beta URL without a token still counts as not configured."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        assert client.get(f"{BASE}/config").json()["beta_configured"] is False


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get(f"{BASE}/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with a row count but keeps the stats."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"{BASE}/{job_id}")
        body = response.json()
        result = body["result"]
        assert body["status"] == "succeeded"
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["assignments_found"] == 1


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job's rows are returned as JSON."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"{BASE}/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [_stub_row()]

    def test_incomplete_returns_409(self, client, hanging_job):
        """Rows are not available while the scan is still running."""
        response = client.get(f"{BASE}/{hanging_job}/rows")
        assert response.status_code == 409

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job id are a 404."""
        assert client.get(f"{BASE}/no-such-id/rows").status_code == 404

    def test_null_fields_from_canvas_do_not_500(self, client, registry, monkeypatch):
        """A row with null SIS id and name (as Canvas can send) still serialises."""
        row = {"assignment_id": 9, "course_id": None, "assignment_name": None, "clarity_type": "Standard Clarity"}
        _use_result(monkeypatch, [row])
        job_id = _start_and_wait(client, registry)
        response = client.get(f"{BASE}/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [row]

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """A job that failed has no rows to return."""
        async def boom(job, request_data, *, canvas):
            """Fake scan that fails outright."""
            raise RuntimeError("Unauthorized")

        monkeypatch.setattr("tools.tii_clarity_courses.routes.run_tii_clarity_courses", boom)
        job_id = _start_and_wait(client, registry)
        assert registry.get(job_id).status == JobStatus.FAILED
        assert client.get(f"{BASE}/{job_id}/rows").status_code == 409


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete(f"{BASE}/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start_and_wait(client, registry)
        response = client.delete(f"{BASE}/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, hanging_job):
        """Cancelling a running scan returns 200 and the job ends CANCELLED."""
        response = client.delete(f"{BASE}/{hanging_job}")
        assert response.status_code == 200
        assert response.json()["job_id"] == hanging_job
        wait_for_job(registry, hanging_job)
        assert registry.get(hanging_job).status == JobStatus.CANCELLED


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE data lines ending with a result event carrying the stats."""
        job_id = client.post(BASE, json={}).json()["job_id"]

        with client.stream("GET", f"{BASE}/{job_id}/stream") as r:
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
        assert events[-1]["data"]["result"]["stats"]["assignments_found"] == 1

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        assert client.get(f"{BASE}/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the job."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"{BASE}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f"tii_clarity_courses_{job_id[:8]}.xlsx" in cd

    def test_xlsx_has_reference_headers_and_rows(self, client, stub_work, registry):
        """The sheet uses the reference tool's column names and order, one row per assignment."""
        job_id = _start_and_wait(client, registry)
        content = client.get(f"{BASE}/{job_id}/download").content

        wb = openpyxl.load_workbook(io.BytesIO(content))
        assert wb.sheetnames == ["TII Clarity Assignments"]
        values = list(wb["TII Clarity Assignments"].iter_rows(values_only=True))
        assert values[0] == ("assignmentIds", "sisCourseIds", "assignmentNames", "clarityType")
        assert values[1] == (50, "THE-101-OL-A", "Essay 1", "Writing Clarity")
        assert len(values) == 2

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A scan with no matches still downloads a valid xlsx with just the header row."""
        _use_result(monkeypatch, [])
        job_id = _start_and_wait(client, registry)

        response = client.get(f"{BASE}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        values = list(wb.active.iter_rows(values_only=True))
        assert values == [("assignmentIds", "sisCourseIds", "assignmentNames", "clarityType")]

    def test_unicode_and_null_values_written(self, client, registry, monkeypatch):
        """Non-ASCII names and a missing SIS id are written without error."""
        _use_result(monkeypatch, [{
            "assignment_id": 1, "course_id": None,
            "assignment_name": "Ensayo — Teología", "clarity_type": "Standard Clarity",
        }])
        job_id = _start_and_wait(client, registry)
        wb = openpyxl.load_workbook(io.BytesIO(client.get(f"{BASE}/{job_id}/download").content))
        row = list(wb.active.iter_rows(values_only=True))[1]
        assert row == (1, None, "Ensayo — Teología", "Standard Clarity")

    def test_incomplete_returns_409(self, client, hanging_job):
        """No download while the scan is still running."""
        assert client.get(f"{BASE}/{hanging_job}/download").status_code == 409

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        assert client.get(f"{BASE}/no-such-id/download").status_code == 404
