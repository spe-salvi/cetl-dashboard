"""Tests for the canvas_tab_auditor router — endpoint contracts, not audit logic."""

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


@pytest.fixture
def registry():
    """A fresh job registry per test."""
    return JobRegistry()


@pytest.fixture
def stub_work(monkeypatch):
    """Stub run_tab_audit so route tests don't touch Canvas."""

    async def _stub(job, request_data, *, canvas):
        """Emit start/progress events and return one canned row."""
        job.emit("start", message="Fetching courses...")
        await asyncio.sleep(0)
        job.emit("progress", completed=1, total=1, pct=100, desc="stubbed")
        return {
            "rows": [
                {"course_id": 1, "sis_id": "SIS-1", "course_code": "C101",
                 "course_name": "Course One", "status": "Yes", "error": None},
            ],
            "stats": {
                "tool_name": request_data.get("tool_name", "Tool"),
                "total_courses": 1, "courses_enabled": 1,
                "courses_disabled": 0, "errors": 0, "success_rate": 100.0,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", _stub)
    return _stub


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas client injected."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


class TestPostValidation:
    def test_missing_tool_name_returns_422(self, client, stub_work):
        """A body without tool_name is rejected."""
        response = client.post("/api/canvas_tab_auditor", json={"term_ids": [121]})
        assert response.status_code == 422

    def test_empty_tool_name_returns_422(self, client, stub_work):
        """An empty tool_name is rejected."""
        response = client.post("/api/canvas_tab_auditor", json={"tool_name": "", "term_ids": [121]})
        assert response.status_code == 422

    def test_tool_name_and_term_is_accepted(self, client, stub_work):
        """A tool name plus one term is accepted."""
        response = client.post("/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]})
        assert response.status_code == 202

    @pytest.mark.parametrize("body", [{"tool_name": "Zoom"}, {"tool_name": "Zoom", "term_ids": []}])
    def test_missing_term_ids_returns_422(self, client, stub_work, body):
        """Missing or empty term_ids is rejected."""
        response = client.post("/api/canvas_tab_auditor", json=body)
        assert response.status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 100 is rejected."""
        response = client.post(
            "/api/canvas_tab_auditor",
            json={"tool_name": "Zoom", "term_ids": [121], "concurrency": 500},
        )
        assert response.status_code == 422

    def test_term_ids_accepted(self, client, stub_work):
        """Several term IDs in one request are accepted."""
        response = client.post(
            "/api/canvas_tab_auditor",
            json={"tool_name": "Zoom", "term_ids": [100, 200]},
        )
        assert response.status_code == 202

    def test_zero_concurrency_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post(
            "/api/canvas_tab_auditor",
            json={"tool_name": "Zoom", "term_ids": [121], "concurrency": 0},
        )
        assert response.status_code == 422

    def test_non_numeric_term_id_returns_422(self, client, stub_work):
        """A term ID that isn't a whole number is rejected."""
        response = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": ["fall"]},
        )
        assert response.status_code == 422

    def test_request_passed_to_orchestration_with_default_concurrency(
        self, client, registry, monkeypatch,
    ):
        """The validated body, with concurrency defaulted to 20, is what the job receives."""
        received = {}

        async def capture(job, request_data, *, canvas):
            """Record the request data the route hands to the orchestration."""
            received.update(request_data)
            return {"rows": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", capture)
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121, 122]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        assert received == {"tool_name": "Zoom", "term_ids": [121, 122], "concurrency": 20}


class TestPostResponseShape:
    def test_returns_202_and_job_id(self, client, stub_work):
        """POST answers 202 with the new job's ID."""
        response = client.post("/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]})
        assert response.status_code == 202
        assert "job_id" in response.json()

    def test_job_lands_in_registry(self, client, stub_work, registry):
        """The submitted job is registered under this tool's name."""
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
        ).json()["job_id"]
        assert registry.get(job_id).tool == "canvas_tab_auditor"


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """Getting a job ID that doesn't exist is a 404."""
        response = client.get("/api/canvas_tab_auditor/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The job snapshot replaces the rows with a row_count."""
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/canvas_tab_auditor/{job_id}")
        result = response.json()["result"]
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["total_courses"] == 1

    def test_running_job_has_no_result_yet(self, client, registry, monkeypatch):
        """While running, the snapshot shows status 'running' and a null result."""
        job_id = _start_hanging_job(client, monkeypatch)
        try:
            body = client.get(f"/api/canvas_tab_auditor/{job_id}").json()
            assert body["status"] == "running"
            assert body["result"] is None
            assert body["tool"] == "canvas_tab_auditor"
        finally:
            registry.get(job_id).cancel()

    def test_failed_job_reports_error(self, client, registry, monkeypatch):
        """A job whose work raised shows status 'failed' with the error message."""
        async def boom(job, request_data, *, canvas):
            """Stand-in work that fails the way an unreachable Canvas would."""
            raise RuntimeError("Canvas unreachable")

        monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", boom)
        job_id = _run_job(client, registry)
        body = client.get(f"/api/canvas_tab_auditor/{job_id}").json()
        assert body["status"] == "failed"
        assert body["error"] == "Canvas unreachable"


class TestGetRows:
    def test_incomplete_returns_409(self, client, stub_work, registry, monkeypatch):
        """Asking for rows while the job is still running is a 409."""
        job_id = _start_hanging_job(client, monkeypatch)
        try:
            response = client.get(f"/api/canvas_tab_auditor/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job returns its rows as JSON."""
        job_id = _run_job(client, registry)

        response = client.get(f"/api/canvas_tab_auditor/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["status"] == "Yes"

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for a job ID that doesn't exist is a 404."""
        response = client.get("/api/canvas_tab_auditor/no-such-id/rows")
        assert response.status_code == 404

    def test_rows_match_response_model(self, client, registry, monkeypatch):
        """Every row field, including a null error, comes back exactly as the job stored it."""
        _stub_result(monkeypatch, rows=MIXED_ROWS, stats=MIXED_STATS)
        job_id = _run_job(client, registry)
        assert client.get(f"/api/canvas_tab_auditor/{job_id}/rows").json() == MIXED_ROWS

    def test_empty_run_returns_empty_list(self, client, registry, monkeypatch):
        """A run with no courses returns an empty JSON list, not an error."""
        _stub_result(monkeypatch, rows=[], stats={})
        job_id = _run_job(client, registry)
        response = client.get(f"/api/canvas_tab_auditor/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == []


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling a job ID that doesn't exist is a 404."""
        response = client.delete("/api/canvas_tab_auditor/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A job that already finished can't be cancelled."""
        job_id = _run_job(client, registry)
        response = client.delete(f"/api/canvas_tab_auditor/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, monkeypatch):
        """Cancelling a running job returns 200 and the job ends CANCELLED."""
        job_id = _start_hanging_job(client, monkeypatch)
        response = client.delete(f"/api/canvas_tab_auditor/{job_id}")
        assert response.status_code == 200
        assert response.json() == {"job_id": job_id, "message": "Cancellation requested."}
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED


class TestSSEStream:
    def test_unknown_returns_404(self, client, stub_work):
        """Streaming a job ID that doesn't exist is a 404."""
        response = client.get("/api/canvas_tab_auditor/no-such-id/stream")
        assert response.status_code == 404

    def test_result_event_carries_payload_under_result_key(self, client, stub_work):
        """The final SSE event puts the job's return value at data.result (what the frontend reads)."""
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
        ).json()["job_id"]

        with client.stream("GET", f"/api/canvas_tab_auditor/{job_id}/stream") as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            last = None
            for line in r.iter_lines():
                if line.startswith("data:"):
                    last = json.loads(line[len("data:"):].strip())
                    if last["type"] == "result":
                        break

        assert last["data"]["result"]["stats"]["tool_name"] == "Zoom"

    def test_stream_yields_events(self, client, stub_work):
        """The stream sends a start event first and ends with the result event."""
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
        ).json()["job_id"]

        with client.stream("GET", f"/api/canvas_tab_auditor/{job_id}/stream") as r:
            assert r.status_code == 200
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


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the tool."""
        job_id = client.post(
            "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert "Zoom" in cd

    def test_content_type_is_xlsx(self, client, stub_work, registry):
        """The download is served with the Excel spreadsheet media type."""
        job_id = _run_job(client, registry)
        response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

    def test_filename_includes_tool_name_and_job_prefix(self, client, stub_work, registry):
        """Spaces in the tool name become underscores and the job ID is shortened to 8 chars."""
        job_id = _run_job(client, registry, tool_name="LockDown Browser")
        cd = client.get(f"/api/canvas_tab_auditor/{job_id}/download").headers["content-disposition"]
        assert f'filename="canvas_tab_audit_LockDown_Browser_{job_id[:8]}.xlsx"' in cd

    @pytest.mark.parametrize("tool_name", ["Zoom™", 'Say "Hi"', "Teología/Español"])
    def test_odd_tool_names_still_download(self, client, stub_work, registry, tool_name):
        """Tool names with quotes or non-Latin-1 characters still produce a safe filename."""
        job_id = _run_job(client, registry, tool_name=tool_name)
        response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
        assert response.status_code == 200
        filename = response.headers["content-disposition"].split('filename="', 1)[1].rstrip('"')
        assert filename.endswith(f"_{job_id[:8]}.xlsx")
        assert all(c.isascii() and (c.isalnum() or c in "._-") for c in filename)

    def test_workbook_sheets_split_by_status(self, client, registry, monkeypatch):
        """The workbook has a Summary sheet plus one sheet per status that has rows."""
        _stub_result(monkeypatch, rows=MIXED_ROWS, stats=MIXED_STATS)
        job_id = _run_job(client, registry)

        wb = _open_workbook(client, job_id)
        assert wb.sheetnames == ["Summary", "Enabled", "Disabled", "Errors"]
        assert [c.value for c in wb["Enabled"][1]] == [
            "Course ID", "SIS ID", "Course Code", "Course Name", "Tool Status", "Error",
        ]
        assert [c.value for c in wb["Enabled"][2]][:5] == [1, "S1", "A1", "Alpha", "Yes"]
        assert wb["Disabled"].max_row == 2
        assert [c.value for c in wb["Errors"][2]][4:] == ["Error", "Failed to check tabs for course 3"]

    def test_summary_sheet_values(self, client, registry, monkeypatch):
        """The Summary sheet lists the tool name, counts, and success rate as a percent."""
        _stub_result(monkeypatch, rows=MIXED_ROWS, stats=MIXED_STATS)
        job_id = _run_job(client, registry)

        ws = _open_workbook(client, job_id)["Summary"]
        values = {row[0]: row[1] for row in ws.iter_rows(min_row=2, values_only=True)}
        assert values == {
            "Tool Name": "Zoom", "Total Courses": 3, "Courses WITH Tool": 1,
            "Courses WITHOUT Tool": 1, "Errors": 1, "Success Rate": "66.7%",
        }

    def test_empty_run_has_only_summary_sheet(self, client, registry, monkeypatch):
        """A run with no courses still downloads, with just the Summary sheet."""
        _stub_result(monkeypatch, rows=[], stats={
            "tool_name": "Zoom", "total_courses": 0, "courses_enabled": 0,
            "courses_disabled": 0, "errors": 0, "success_rate": 0.0,
        })
        job_id = _run_job(client, registry)

        wb = _open_workbook(client, job_id)
        assert wb.sheetnames == ["Summary"]

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading a job ID that doesn't exist is a 404."""
        response = client.get("/api/canvas_tab_auditor/no-such-id/download")
        assert response.status_code == 404

    def test_incomplete_returns_409(self, client, registry, monkeypatch):
        """Downloading before the job has finished is a 409."""
        job_id = _start_hanging_job(client, monkeypatch)
        try:
            response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """A job that ended in an error has no report to download."""
        async def boom(job, request_data, *, canvas):
            """Stand-in work that fails the way an unreachable Canvas would."""
            raise RuntimeError("Canvas unreachable")

        monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", boom)
        job_id = _run_job(client, registry)
        response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


MIXED_ROWS = [
    {"course_id": 1, "sis_id": "S1", "course_code": "A1", "course_name": "Alpha",
     "status": "Yes", "error": None},
    {"course_id": 2, "sis_id": "S2", "course_code": "B1", "course_name": "Beta",
     "status": "No", "error": None},
    {"course_id": 3, "sis_id": "S3", "course_code": "C1", "course_name": "Gamma",
     "status": "Error", "error": "Failed to check tabs for course 3"},
]
MIXED_STATS = {
    "tool_name": "Zoom", "total_courses": 3, "courses_enabled": 1,
    "courses_disabled": 1, "errors": 1, "success_rate": 66.7,
}


def _run_job(client, registry, tool_name="Zoom"):
    """POST an audit, wait for it to finish, and return its job ID."""
    job_id = client.post(
        "/api/canvas_tab_auditor", json={"tool_name": tool_name, "term_ids": [121]},
    ).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


def _start_hanging_job(client, monkeypatch):
    """Start a job whose work never finishes on its own, and return its ID."""
    async def hang(job, request_data, *, canvas):
        """Stand-in work that is still running while the test makes its request."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", hang)
    return client.post(
        "/api/canvas_tab_auditor", json={"tool_name": "Zoom", "term_ids": [121]},
    ).json()["job_id"]


def _stub_result(monkeypatch, *, rows, stats):
    """Make run_tab_audit return the given rows and stats without touching Canvas."""
    async def _stub(job, request_data, *, canvas):
        """Emit start/progress events and return one canned row."""
        return {"rows": rows, "stats": stats, "metrics": {}}

    monkeypatch.setattr("tools.canvas_tab_auditor.routes.run_tab_audit", _stub)


def _open_workbook(client, job_id):
    """Download the job's report and open it with openpyxl."""
    response = client.get(f"/api/canvas_tab_auditor/{job_id}/download")
    assert response.status_code == 200
    return openpyxl.load_workbook(io.BytesIO(response.content))
