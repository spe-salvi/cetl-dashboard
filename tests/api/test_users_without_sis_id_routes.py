"""Tests for the users_without_sis_id router — endpoint contracts, not report logic."""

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
from elearning_shared.jobs import JobRegistry

ROUTES = "tools.users_without_sis_id.routes.run_users_without_sis_audit"

ROW = {
    "id": 1, "name": "User One", "sortable_name": "One, User",
    "login_id": "user1", "email": "u1@test.edu",
    "created_at": "2026-01-01T00:00:00Z", "last_login": "",
}


@pytest.fixture
def registry():
    """A fresh job registry per test so jobs never leak between tests."""
    return JobRegistry()


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real pipeline with one that returns a single row, and record the request it got."""
    seen: list[dict] = []

    async def _stub(job, request_data, *, canvas):
        """Fake pipeline: one start event, one row, fixed stats."""
        seen.append(request_data)
        job.emit("start", message="Scanning...")
        await asyncio.sleep(0)
        return {
            "rows": [dict(ROW)],
            "stats": {
                "total_scanned": 5, "without_sis_id": 1,
                "permission_warning": False, "verify_logins": True, "unverified": 0,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr(ROUTES, _stub)
    return seen


@pytest.fixture
def hanging_work(monkeypatch):
    """Replace the pipeline with one that sleeps until cancelled, to test incomplete-job paths."""
    async def hang(job, request_data, *, canvas):
        """Fake pipeline that never finishes on its own."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr(ROUTES, hang)


@pytest.fixture
def client(registry):
    """A TestClient with the registry and a dummy Canvas client injected, lifespan running."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _finished_job(client, registry) -> str:
    """POST an empty body, wait for the job to finish, and return its id."""
    job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestPostValidation:
    def test_empty_body_is_accepted(self, client, stub_work):
        """Every field is optional — account_id defaults, verify_logins defaults True."""
        response = client.post("/api/users_without_sis_id", json={})
        assert response.status_code == 202
        assert "job_id" in response.json()

    def test_defaults_passed_to_pipeline(self, client, stub_work, registry):
        """An empty body reaches the pipeline with the documented defaults filled in."""
        _finished_job(client, registry)
        assert stub_work[0] == {"account_id": None, "verify_logins": True, "concurrency": 20}

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 50 is rejected."""
        response = client.post(
            "/api/users_without_sis_id", json={"concurrency": 999},
        )
        assert response.status_code == 422

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post("/api/users_without_sis_id", json={"concurrency": 0})
        assert response.status_code == 422

    def test_non_numeric_account_id_returns_422(self, client, stub_work):
        """A non-numeric account id is rejected with a pydantic error list."""
        response = client.post("/api/users_without_sis_id", json={"account_id": "abc"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_zero_account_id_returns_422(self, client, stub_work):
        """Account 0 is rejected rather than silently falling back to the default account."""
        response = client.post("/api/users_without_sis_id", json={"account_id": 0})
        assert response.status_code == 422

    def test_verify_logins_false_accepted(self, client, stub_work):
        """Turning verification off is a valid request."""
        response = client.post(
            "/api/users_without_sis_id", json={"verify_logins": False},
        )
        assert response.status_code == 202


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/users_without_sis_id/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with row_count but keeps stats."""
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}")
        body = response.json()
        result = body["result"]
        assert body["status"] == "succeeded"
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["total_scanned"] == 5

    def test_running_job_has_no_result(self, client, hanging_work, registry):
        """A job still running reports its status and no result yet."""
        job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]
        try:
            body = client.get(f"/api/users_without_sis_id/{job_id}").json()
            assert body["status"] in {"pending", "running"}
            assert body["result"] is None
        finally:
            registry.get(job_id).cancel()


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job's rows come back as JSON."""
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [ROW]

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Rows for a job that's still running are a 409."""
        job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]
        try:
            response = client.get(f"/api/users_without_sis_id/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job are a 404."""
        response = client.get("/api/users_without_sis_id/no-such-id/rows")
        assert response.status_code == 404

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """A job whose pipeline raised has no rows to serve."""
        async def boom(job, request_data, *, canvas):
            """Fake pipeline that fails immediately."""
            raise RuntimeError("Canvas exploded")

        monkeypatch.setattr(ROUTES, boom)
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete("/api/users_without_sis_id/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _finished_job(client, registry)
        response = client.delete(f"/api/users_without_sis_id/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, hanging_work, registry):
        """Cancelling a running job succeeds and the job ends CANCELLED."""
        job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]

        response = client.delete(f"/api/users_without_sis_id/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends the pipeline's events as SSE frames, ending with result."""
        job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]

        with client.stream("GET", f"/api/users_without_sis_id/{job_id}/stream") as r:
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
        # The frontend reads stats from data.result, not data.value.
        assert events[-1]["data"]["result"]["stats"]["without_sis_id"] == 1

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        response = client.get("/api/users_without_sis_id/no-such-id/stream")
        assert response.status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the job."""
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f"users_without_sis_id_{job_id[:8]}.xlsx" in cd

    def test_xlsx_sheet_headers_and_row(self, client, stub_work, registry):
        """The workbook has one named sheet with friendly headers and the row's values in order."""
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/download")
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Users Without SIS ID"]
        values = list(wb["Users Without SIS ID"].iter_rows(values_only=True))
        assert values[0] == (
            "Canvas ID", "Name", "Sortable Name", "Login ID", "Email", "Created At", "Last Login",
        )
        assert values[1][:6] == (1, "User One", "One, User", "user1", "u1@test.edu", "2026-01-01T00:00:00Z")
        assert len(values) == 2

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run that found nobody still downloads a valid workbook with just the header row."""
        async def empty_stub(job, request_data, *, canvas):
            """Fake pipeline that finds no users."""
            return {"rows": [], "stats": {
                "total_scanned": 0, "without_sis_id": 0,
                "permission_warning": False, "verify_logins": True,
            }, "metrics": {}}

        monkeypatch.setattr(ROUTES, empty_stub)
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        values = list(openpyxl.load_workbook(io.BytesIO(response.content)).active.iter_rows(values_only=True))
        assert values == [(
            "Canvas ID", "Name", "Sortable Name", "Login ID", "Email", "Created At", "Last Login",
        )]

    def test_unicode_names_survive_xlsx(self, client, registry, monkeypatch):
        """Accented names are written to the workbook unchanged."""
        async def unicode_stub(job, request_data, *, canvas):
            """Fake pipeline returning one row with a non-ASCII name."""
            return {"rows": [{**ROW, "name": "José Ñúñez"}], "stats": {}, "metrics": {}}

        monkeypatch.setattr(ROUTES, unicode_stub)
        job_id = _finished_job(client, registry)

        response = client.get(f"/api/users_without_sis_id/{job_id}/download")
        sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
        assert sheet.cell(row=2, column=2).value == "José Ñúñez"

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        response = client.get("/api/users_without_sis_id/no-such-id/download")
        assert response.status_code == 404

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Downloading a still-running job is a 409."""
        job_id = client.post("/api/users_without_sis_id", json={}).json()["job_id"]
        try:
            response = client.get(f"/api/users_without_sis_id/{job_id}/download")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()
