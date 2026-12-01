"""Tests for the publish_courses router — endpoint contracts, not report logic."""

from __future__ import annotations

import asyncio
import io
import json

import httpx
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


def _stub_row(status="success"):
    """Makes one result row shaped like the real orchestrator's output."""
    return {
        "course_id": 1, "sis_course_id": "202610-PHL-OL-1", "name": "Ethics",
        "previous_state": "unpublished", "action": "publish", "status": status,
        "detail": "", "timestamp": "2026-01-01T00:00:00Z",
    }


@pytest.fixture
def stub_work(monkeypatch):
    """Replaces the real pipeline with a quick fake so routes can be tested without Canvas."""
    async def _stub(job, request_data, *, canvas):
        """Fake pipeline: emits a start event and returns one row."""
        job.emit("start", message="Resolving enrollment term...")
        await asyncio.sleep(0)
        dry_run = request_data.get("dry_run", False)
        return {
            "rows": [_stub_row("dry_run" if dry_run else "success")],
            "stats": {
                "term_id": 1, "term_name": "Fall 2026", "action": request_data.get("action"),
                "modality_filter": request_data.get("modality", "all"), "dry_run": dry_run,
                "total_in_term": 1, "matched_filter": 1,
                "counts": {"dry_run" if dry_run else "success": 1},
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", _stub)
    return _stub


async def _hang(job, request_data, *, canvas):
    """Fake pipeline that never finishes, for testing 'not complete yet' responses."""
    await asyncio.sleep(10)
    return {"rows": [], "stats": {}, "metrics": {}}


def _post_and_wait(client, registry, body=None):
    """Posts a run and waits for the job to finish; returns the job id."""
    job_id = client.post(
        "/api/publish_courses", json=body or {"term_id": 1, "action": "publish"},
    ).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


def _open_xlsx(content: bytes):
    """Opens xlsx bytes with openpyxl so tests can read the cells."""
    return openpyxl.load_workbook(io.BytesIO(content))


@pytest.fixture
def client(registry):
    """A TestClient with the registry and a dummy Canvas plugged in."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A request with a term id and action is accepted (202)."""
        response = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        )
        assert response.status_code == 202

    def test_neither_term_id_nor_term_name_returns_422(self, client, stub_work):
        """Leaving out both term id and term name is a 422."""
        response = client.post("/api/publish_courses", json={"action": "publish"})
        assert response.status_code == 422

    def test_both_term_id_and_term_name_returns_422(self, client, stub_work):
        """Giving both term id and term name is a 422."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "term_name": "Fall 2026", "action": "publish"},
        )
        assert response.status_code == 422

    def test_missing_action_returns_422(self, client, stub_work):
        """A missing action is a 422."""
        response = client.post("/api/publish_courses", json={"term_id": 1})
        assert response.status_code == 422

    def test_invalid_action_returns_422(self, client, stub_work):
        """An action other than publish/unpublish is a 422."""
        response = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "delete"},
        )
        assert response.status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 50 is a 422."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "concurrency": 999},
        )
        assert response.status_code == 422

    def test_term_name_accepted(self, client, stub_work):
        """A term name alone is accepted."""
        response = client.post(
            "/api/publish_courses", json={"term_name": "Fall 2026", "action": "unpublish"},
        )
        assert response.status_code == 202

    def test_dry_run_accepted(self, client, stub_work):
        """A dry-run request is accepted."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "dry_run": True},
        )
        assert response.status_code == 202


class TestListTerms:
    def test_returns_terms(self, client, monkeypatch, registry):
        """GET /terms returns the term list from Canvas."""
        def handler(request):
            """Fake Canvas returning one term."""
            return httpx.Response(200, json=[
                {"id": 1, "name": "Fall 2026", "start_at": "2026-08-01T00:00:00Z"},
            ])

        transport = httpx.MockTransport(handler)
        http_client = httpx.AsyncClient(transport=transport)

        from elearning_shared.clients.canvas_client import CanvasClient
        canvas = CanvasClient(base_url="https://canvas.test", token="tok", http_client=http_client)
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        response = client.get("/api/publish_courses/terms")
        assert response.status_code == 200
        body = response.json()
        assert body[0]["id"] == 1
        assert body[0]["name"] == "Fall 2026"


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/publish_courses/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The job snapshot reports row_count instead of the full rows."""
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/publish_courses/{job_id}")
        result = response.json()["result"]
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["term_name"] == "Fall 2026"


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job's rows come back as JSON."""
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/publish_courses/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["course_id"] == 1

    def test_incomplete_returns_409(self, client, registry, monkeypatch):
        """Asking for rows before the job finishes is a 409."""
        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", _hang)
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        try:
            response = client.get(f"/api/publish_courses/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job id is a 404."""
        response = client.get("/api/publish_courses/no-such-id/rows")
        assert response.status_code == 404

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """Rows for a job that failed is a 409."""
        async def boom(job, request_data, *, canvas):
            """Fake pipeline that fails immediately."""
            raise RuntimeError("term lookup failed")

        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", boom)
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/publish_courses/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job id is a 404."""
        response = client.delete("/api/publish_courses/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """Cancelling a finished job is a 409."""
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.delete(f"/api/publish_courses/{job_id}")
        assert response.status_code == 409


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The SSE stream sends a start event and ends with the result."""
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]

        with client.stream("GET", f"/api/publish_courses/{job_id}/stream") as r:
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
        """A finished real run downloads as an xlsx named with _run_."""
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/publish_courses/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert ".xlsx" in cd
        assert "_run_" in cd

    def test_dry_run_is_also_downloadable(self, client, stub_work, registry):
        """A dry-run preview downloads as an xlsx named with DRYRUN."""
        # Explicit user requirement: previews must be downloadable too.
        job_id = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "dry_run": True},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/publish_courses/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        cd = response.headers.get("content-disposition", "")
        assert "DRYRUN" in cd

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no rows still downloads a header-only workbook."""
        async def empty_stub(job, request_data, *, canvas):
            """Fake pipeline that returns no rows."""
            return {
                "rows": [], "stats": {
                    "term_id": 1, "term_name": "Fall 2026", "action": "publish",
                    "modality_filter": "all", "dry_run": False,
                    "total_in_term": 0, "matched_filter": 0, "counts": {},
                }, "metrics": {},
            }

        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", empty_stub)

        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/publish_courses/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        ws = _open_xlsx(response.content).active
        assert ws.title == "Publish-Unpublish Results"
        assert ws.max_row == 1  # header only
        assert ws["A1"].value == "Canvas ID"

    def test_real_run_workbook_sheet_headers_and_row(self, client, stub_work, registry):
        """Regression for the '/' sheet-name crash: real-run workbook has the right sheet, headers and row."""
        job_id = _post_and_wait(client, registry)
        response = client.get(f"/api/publish_courses/{job_id}/download")
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        wb = _open_xlsx(response.content)
        assert wb.sheetnames == ["Publish-Unpublish Results"]
        ws = wb.active
        headers = [c.value for c in ws[1]]
        assert headers == [
            "Canvas ID", "SIS Course ID", "Name", "Previous State",
            "Action", "Status", "Detail", "Timestamp",
        ]
        row = [c.value for c in ws[2]]
        assert row[:6] == [1, "202610-PHL-OL-1", "Ethics", "unpublished", "publish", "success"]
        assert ws.max_row == 2

    def test_dry_run_workbook_uses_preview_sheet(self, client, stub_work, registry):
        """A dry-run workbook uses the 'Dry Run Preview' sheet."""
        job_id = _post_and_wait(
            client, registry, {"term_id": 1, "action": "publish", "dry_run": True},
        )
        response = client.get(f"/api/publish_courses/{job_id}/download")
        ws = _open_xlsx(response.content).active
        assert ws.title == "Dry Run Preview"
        assert ws.cell(row=2, column=6).value == "dry_run"

    def test_filename_includes_job_id_prefix(self, client, stub_work, registry):
        """The download filename includes the first 8 characters of the job id."""
        job_id = _post_and_wait(client, registry)
        response = client.get(f"/api/publish_courses/{job_id}/download")
        cd = response.headers["content-disposition"]
        assert f'filename="publish_courses_run_{job_id[:8]}.xlsx"' in cd

    def test_unicode_course_names_round_trip(self, client, registry, monkeypatch):
        """Non-English course names survive the trip into the workbook."""
        async def unicode_stub(job, request_data, *, canvas):
            """Fake pipeline returning a row with a unicode course name."""
            row = _stub_row()
            row["name"] = "Théologie — Ἀγάπη 101"
            return {"rows": [row], "stats": {"dry_run": False}, "metrics": {}}

        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", unicode_stub)
        job_id = _post_and_wait(client, registry)
        response = client.get(f"/api/publish_courses/{job_id}/download")
        assert _open_xlsx(response.content).active["C2"].value == "Théologie — Ἀγάπη 101"

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job id is a 404."""
        response = client.get("/api/publish_courses/no-such-id/download")
        assert response.status_code == 404

    def test_incomplete_returns_409(self, client, registry, monkeypatch):
        """Downloading before the job finishes is a 409."""
        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", _hang)
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        try:
            response = client.get(f"/api/publish_courses/{job_id}/download")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()


class TestMoreValidation:
    def test_invalid_online_sis_pattern_returns_422(self, client, stub_work):
        """A broken online_sis_pattern regex is a 422."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "online_sis_pattern": "-OL-("},
        )
        assert response.status_code == 422
        assert "online_sis_pattern" in response.text

    def test_valid_online_sis_pattern_accepted(self, client, stub_work):
        """A valid online_sis_pattern regex is accepted."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "online_sis_pattern": r"^WEB-\d+"},
        )
        assert response.status_code == 202

    def test_invalid_modality_returns_422(self, client, stub_work):
        """A modality other than all/online/onground is a 422."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "modality": "hybrid"},
        )
        assert response.status_code == 422

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency of 0 is a 422."""
        response = client.post(
            "/api/publish_courses",
            json={"term_id": 1, "action": "publish", "concurrency": 0},
        )
        assert response.status_code == 422

    def test_request_defaults_passed_to_work(self, client, registry, monkeypatch):
        """Defaults (modality all, dry_run off, concurrency 20) reach the pipeline."""
        seen = {}

        async def capture(job, request_data, *, canvas):
            """Fake pipeline that records the request data it was given."""
            seen.update(request_data)
            return {"rows": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", capture)
        _post_and_wait(client, registry, {"term_id": 3, "action": "unpublish"})
        assert seen["modality"] == "all"
        assert seen["dry_run"] is False
        assert seen["concurrency"] == 20
        assert seen["action"] == "unpublish"


class TestDeleteRunning:
    def test_running_job_cancelled(self, client, registry, monkeypatch):
        """Cancelling a running job returns 200 and the job ends up cancelled."""
        monkeypatch.setattr("tools.publish_courses.routes.run_publish_courses", _hang)
        job_id = client.post(
            "/api/publish_courses", json={"term_id": 1, "action": "publish"},
        ).json()["job_id"]
        response = client.delete(f"/api/publish_courses/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


class TestListTermsShape:
    def _canvas(self, handler):
        """Builds a CanvasClient whose HTTP calls go to `handler`."""
        from elearning_shared.clients.canvas_client import CanvasClient
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return CanvasClient(base_url="https://canvas.test", token="tok", http_client=http_client)

    def test_account_id_query_param_overrides_default(self, client, monkeypatch):
        """An account_id query param overrides the default account for /terms."""
        seen = {}

        def handler(request):
            """Fake Canvas that records the request path."""
            seen["path"] = request.url.path
            return httpx.Response(200, json=[])

        canvas = self._canvas(handler)
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
        response = client.get("/api/publish_courses/terms?account_id=42")
        assert response.status_code == 200
        assert seen["path"] == "/api/v1/accounts/42/terms"

    def test_term_without_name_or_dates_is_normalized(self, client, monkeypatch):
        """A term with no name or dates comes back with the id as name and null dates."""
        def handler(request):
            """Fake Canvas returning a bare term inside the enrollment_terms wrapper."""
            return httpx.Response(200, json={"enrollment_terms": [{"id": 9}]})

        canvas = self._canvas(handler)
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
        response = client.get("/api/publish_courses/terms")
        assert response.json() == [{"id": 9, "name": "9", "start_at": None, "end_at": None}]
