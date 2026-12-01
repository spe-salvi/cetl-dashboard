"""Tests for the respondus_settings router — endpoint contracts, not audit logic."""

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


@pytest.fixture
def registry():
    """A fresh job registry for each test."""
    return JobRegistry()


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real audit with a quick stub that returns one row per sheet."""
    async def _stub(job, request_data, *, canvas):
        """Stand-in audit: emits start/progress and returns a fixed one-course result."""
        job.emit("start", message="Fetching courses...")
        await asyncio.sleep(0)
        job.emit("progress", completed=1, total=1, pct=100, desc="stubbed")
        return {
            "errors": [{"sis_course_id": "S1", "course_name": "A",
                        "errors": ["Tab not enabled", "Module not published"]}],
            "items": [{"sis_course_id": "S1", "item_name": "X", "in_mod": False,
                       "mod_pub": False, "item_pub": False, "exists": False, "item_type": ""}],
            "summary": [{
                "sis_course_id": "S1", "course_name": "A", "any_present": False,
                "tab_enabled": False, "has_page": False, "has_file": False,
                "has_link": False, "has_classic_quiz": False, "has_new_quiz": False,
            }],
            "stats": {"total_courses": 1, "courses_with_errors": 1, "api_errors": 0},
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", _stub)
    return _stub


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas client injected; kept open so jobs keep running."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def hanging_job(client, registry, monkeypatch):
    """Start a job whose work never finishes, yield its id, and cancel it afterwards."""
    async def hang(job, request_data, *, canvas):
        """Stand-in audit that sleeps long enough to stay RUNNING for the whole test."""
        await asyncio.sleep(10)
        return {}

    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", hang)
    job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
    yield job_id
    registry.get(job_id).cancel()


class TestPostValidation:
    def test_missing_term_ids_returns_422(self, client, stub_work):
        """A body without term_ids is rejected."""
        response = client.post("/api/respondus_settings", json={})
        assert response.status_code == 422

    def test_empty_term_ids_returns_422(self, client, stub_work):
        """An empty term list is rejected so nobody runs an accidental all-terms audit."""
        response = client.post("/api/respondus_settings", json={"term_ids": []})
        assert response.status_code == 422

    def test_valid_term_ids_accepted(self, client, stub_work):
        """A body with one term id starts a job (202)."""
        response = client.post("/api/respondus_settings", json={"term_ids": [100]})
        assert response.status_code == 202

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 50 is rejected."""
        response = client.post(
            "/api/respondus_settings", json={"term_ids": [100], "concurrency": 999},
        )
        assert response.status_code == 422

    def test_non_integer_term_id_returns_422(self, client, stub_work):
        """A term id that isn't a whole number is rejected with a pydantic error list."""
        response = client.post("/api/respondus_settings", json={"term_ids": ["abc"]})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post(
            "/api/respondus_settings", json={"term_ids": [100], "concurrency": 0},
        )
        assert response.status_code == 422

    def test_request_reaches_pipeline_with_defaults(self, client, registry, monkeypatch):
        """The validated body (with default concurrency filled in) is what the pipeline receives."""
        seen = {}

        async def capture(job, request_data, *, canvas):
            """Stand-in audit that records the request it was given."""
            seen.update(request_data)
            return {}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", capture)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [117, 118]}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert seen == {"term_ids": [117, 118], "concurrency": 20}


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """Status for a job id that was never created is a 404."""
        response = client.get("/api/respondus_settings/no-such-id")
        assert response.status_code == 404

    def test_sheets_collapsed_to_counts(self, client, stub_work, registry):
        """The status snapshot replaces the three sheets with counts but keeps stats."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}")
        result = response.json()["result"]
        assert "errors" not in result
        assert "items" not in result
        assert "summary" not in result
        assert result["errors_count"] == 1
        assert result["items_count"] == 1
        assert result["summary_count"] == 1
        assert result["stats"]["total_courses"] == 1


class TestGetRows:
    def test_returns_summary_rows(self, client, stub_work, registry):
        """Completed rows endpoint returns the summary sheet."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["sis_course_id"] == "S1"

    def test_incomplete_returns_409(self, client, hanging_job):
        """Asking for rows while the job is still running is a 409, not empty data."""
        response = client.get(f"/api/respondus_settings/{hanging_job}/rows")
        assert response.status_code == 409

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for a job id that was never created is a 404."""
        response = client.get("/api/respondus_settings/no-such-id/rows")
        assert response.status_code == 404

    def test_empty_summary_returns_empty_list(self, client, registry, monkeypatch):
        """A run that matched no courses returns [] rather than an error."""
        async def empty_stub(job, request_data, *, canvas):
            """Stand-in audit that finds no courses."""
            return {"errors": [], "items": [], "summary": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", empty_stub)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == []

    def test_rows_match_summary_schema(self, client, stub_work, registry):
        """Each row carries exactly the Course Summary fields."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)

        row = client.get(f"/api/respondus_settings/{job_id}/rows").json()[0]
        assert set(row) == {
            "sis_course_id", "course_name", "any_present", "tab_enabled", "has_page",
            "has_file", "has_link", "has_classic_quiz", "has_new_quiz",
        }


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling a job id that was never created is a 404."""
        response = client.delete("/api/respondus_settings/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.delete(f"/api/respondus_settings/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, hanging_job):
        """DELETE on a running job returns 200 and the job ends CANCELLED."""
        response = client.delete(f"/api/respondus_settings/{hanging_job}")
        assert response.status_code == 200
        wait_for_job(registry, hanging_job)
        assert registry.get(hanging_job).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The SSE stream delivers start through result as `data:` frames."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]

        with client.stream("GET", f"/api/respondus_settings/{job_id}/stream") as r:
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
        """A completed job downloads as an xlsx attachment."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert ".xlsx" in cd

    def test_download_with_empty_sheets(self, client, registry, monkeypatch):
        """A run with no rows still downloads a valid workbook with header-only sheets."""
        async def empty_stub(job, request_data, *, canvas):
            """Stand-in audit that finds no courses."""
            return {"errors": [], "items": [], "summary": [],
                    "stats": {"total_courses": 0, "courses_with_errors": 0, "api_errors": 0},
                    "metrics": {}}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", empty_stub)

        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"

        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Errors", "Items", "Course Summary"]
        assert [c.value for c in wb["Errors"][1]] == ["SIS Course ID", "Course Name", "Error(s)"]
        assert wb["Errors"].max_row == 1
        assert wb["Course Summary"].max_row == 1

    def test_content_type_is_xlsx(self, client, stub_work, registry):
        """The download is served with the spreadsheet media type and a job-specific filename."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert f"respondus_settings_{job_id[:8]}.xlsx" in response.headers["content-disposition"]

    def test_workbook_has_three_sheets_with_expected_rows(self, client, stub_work, registry):
        """The Errors, Items and Course Summary sheets hold the job's rows under the reference headers."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        wb = openpyxl.load_workbook(
            io.BytesIO(client.get(f"/api/respondus_settings/{job_id}/download").content)
        )

        assert wb.sheetnames == ["Errors", "Items", "Course Summary"]
        errors = list(wb["Errors"].iter_rows(values_only=True))
        assert errors[0] == ("SIS Course ID", "Course Name", "Error(s)")
        assert errors[1] == ("S1", "A", "Tab not enabled; Module not published")

        items = list(wb["Items"].iter_rows(values_only=True))
        assert items[0] == (
            "SIS Course ID", "Item Name", "In Modules", "Module Published",
            "Item Published", "Item Exists", "Item Type",
        )
        assert items[1][:2] == ("S1", "X")

        summary = list(wb["Course Summary"].iter_rows(values_only=True))
        assert summary[0] == (
            "SIS Course ID", "Course Name", "Any Respondus Items Present", "Tab Enabled",
            "Has Page", "Has File/Guide", "Has Link", "Has Classic Quiz", "Has New Quiz",
        )
        assert summary[1][0] == "S1"
        assert summary[1][3] is False

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading a job id that was never created is a 404."""
        assert client.get("/api/respondus_settings/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, hanging_job):
        """Downloading before the job finishes is a 409."""
        assert client.get(f"/api/respondus_settings/{hanging_job}/download").status_code == 409

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """A job whose pipeline raised has no report to download."""
        async def boom(job, request_data, *, canvas):
            """Stand-in audit that fails outright."""
            raise RuntimeError("listing failed")

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", boom)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert client.get(f"/api/respondus_settings/{job_id}/download").status_code == 409
