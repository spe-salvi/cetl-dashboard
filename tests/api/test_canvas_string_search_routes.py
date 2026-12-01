"""Tests for the canvas_string_search router — endpoint contracts, not search logic."""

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
from elearning_shared.jobs import JobRegistry

URL = "/api/canvas_string_search"
VALID_BODY = {"course_sis_ids": ["ETH-101"], "search_type": "string", "search_string": "x"}


@pytest.fixture
def registry():
    """A fresh job registry injected into the app for each test."""
    return JobRegistry()


def _stub_row():
    """One matched-page row in the shape the orchestration returns."""
    return {
        "course_sis_id": "ETH-101", "course_id": 42, "item_name": "Syllabus",
        "item_type": "Page", "item_url": "https://canvas.test/courses/42/pages/syllabus",
        "search_term": "ohiolink", "string_in": "Description", "num_appears": 1,
    }


@pytest.fixture
def captured():
    """Collects the request_data each stubbed job receives."""
    return []


@pytest.fixture
def stub_work(monkeypatch, captured):
    """Replace the real search with a quick stub that returns one row."""
    async def _stub(job, request_data, *, canvas):
        """Fake run_string_search: emit start, then return one row and stats."""
        captured.append(request_data)
        job.emit("start", message="Searching...")
        await asyncio.sleep(0)
        return {
            "rows": [_stub_row()],
            "stats": {
                "search_type": request_data.get("search_type", "string"),
                "search_terms": [request_data.get("search_string", "")],
                "courses_requested": len(request_data.get("course_sis_ids", [])),
                "courses_found": len(request_data.get("course_sis_ids", [])),
                "courses_not_found": [], "courses_failed": [], "items_found": 1,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.canvas_string_search.routes.run_string_search", _stub)
    return _stub


@pytest.fixture
def hanging_work(monkeypatch):
    """Replace the real search with one that never finishes on its own."""
    async def hang(job, request_data, *, canvas):
        """Fake run_string_search that sleeps long enough to be cancelled or polled mid-run."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.canvas_string_search.routes.run_string_search", hang)


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas client injected; keeps the app loop alive."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, body=VALID_BODY) -> str:
    """POST a search and return its job id."""
    response = client.post(URL, json=body)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


class TestPostValidation:
    def test_valid_string_search_accepted(self, client, stub_work):
        """A string search with courses and a term is accepted with 202."""
        response = client.post(
            URL, json={"course_sis_ids": ["ETH-101"], "search_type": "string", "search_string": "ohiolink"},
        )
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_valid_library_search_accepted(self, client, stub_work):
        """A library search with courses is accepted with 202."""
        response = client.post(URL, json={"course_sis_ids": ["ETH-101"], "search_type": "library"})
        assert response.status_code == 202

    def test_empty_course_list_returns_422(self, client, stub_work):
        """An empty course list is rejected."""
        response = client.post(
            URL, json={"course_sis_ids": [], "search_type": "string", "search_string": "x"},
        )
        assert response.status_code == 422

    def test_missing_course_list_returns_422(self, client, stub_work):
        """Leaving out course_sis_ids is rejected."""
        response = client.post(URL, json={"search_type": "string", "search_string": "x"})
        assert response.status_code == 422

    def test_string_mode_without_search_string_returns_422(self, client, stub_work):
        """String mode with no search_string is rejected."""
        response = client.post(URL, json={"course_sis_ids": ["ETH-101"], "search_type": "string"})
        assert response.status_code == 422

    def test_string_mode_with_whitespace_search_string_returns_422(self, client, stub_work):
        """String mode with only spaces as the term is rejected with a readable message."""
        response = client.post(
            URL, json={"course_sis_ids": ["ETH-101"], "search_type": "string", "search_string": "   "},
        )
        assert response.status_code == 422
        assert "search_string is required" in json.dumps(response.json()["detail"])

    def test_library_mode_without_search_string_is_fine(self, client, stub_work):
        """Library mode doesn't need a search_string."""
        response = client.post(URL, json={"course_sis_ids": ["ETH-101"], "search_type": "library"})
        assert response.status_code == 202

    def test_invalid_search_type_returns_422(self, client, stub_work):
        """An unknown search_type is rejected."""
        response = client.post(
            URL, json={"course_sis_ids": ["ETH-101"], "search_type": "bogus", "search_string": "x"},
        )
        assert response.status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency above 20 is rejected."""
        response = client.post(URL, json={**VALID_BODY, "concurrency": 999})
        assert response.status_code == 422

    def test_concurrency_zero_returns_422(self, client, stub_work):
        """Concurrency below 1 is rejected."""
        response = client.post(URL, json={**VALID_BODY, "concurrency": 0})
        assert response.status_code == 422

    def test_non_numeric_account_id_returns_422(self, client, stub_work):
        """A non-numeric account_id is rejected."""
        response = client.post(URL, json={**VALID_BODY, "account_id": "abc"})
        assert response.status_code == 422

    def test_multi_course_accepted(self, client, stub_work):
        """Several SIS IDs in one request are accepted."""
        response = client.post(
            URL, json={"course_sis_ids": ["A", "B", "C"], "search_type": "string", "search_string": "x"},
        )
        assert response.status_code == 202

    def test_defaults_are_filled_in_for_the_job(self, client, stub_work, captured, registry):
        """Omitted fields reach the job with their defaults (string mode, concurrency 20, no account)."""
        job_id = _start(client, {"course_sis_ids": ["A"], "search_string": "x"})
        wait_for_job(registry, job_id)
        assert captured[0] == {
            "account_id": None, "course_sis_ids": ["A"], "search_type": "string",
            "search_string": "x", "concurrency": 20,
        }


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get(f"{URL}/no-such-id")
        assert response.status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the full row list with row_count and keeps stats."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"{URL}/{job_id}")
        body = response.json()
        assert body["status"] == "succeeded"
        assert "rows" not in body["result"]
        assert body["result"]["row_count"] == 1
        assert body["result"]["stats"]["items_found"] == 1

    def test_running_job_has_no_result_yet(self, client, hanging_work, registry):
        """A job still in progress reports its status with no result."""
        job_id = _start(client)
        try:
            body = client.get(f"{URL}/{job_id}").json()
            assert body["status"] in ("pending", "running")
            assert body.get("result") is None
        finally:
            registry.get(job_id).cancel()


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job serves its full row list."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"{URL}/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [_stub_row()]

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Rows for a job still running are a 409."""
        job_id = _start(client)
        try:
            response = client.get(f"{URL}/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job are a 404."""
        assert client.get(f"{URL}/no-such-id/rows").status_code == 404

    def test_failed_job_returns_409_with_status(self, client, registry, monkeypatch):
        """Rows for a job that crashed are a 409 that names the failed status."""
        async def boom(job, request_data, *, canvas):
            """Fake run_string_search that fails outright."""
            raise RuntimeError("Canvas exploded")

        monkeypatch.setattr("tools.canvas_string_search.routes.run_string_search", boom)
        job_id = _start(client)
        wait_for_job(registry, job_id)
        response = client.get(f"{URL}/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete(f"{URL}/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start(client)
        wait_for_job(registry, job_id)
        response = client.delete(f"{URL}/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, hanging_work, registry):
        """Cancelling a running job returns 200 and the job ends up cancelled."""
        job_id = _start(client)
        response = client.delete(f"{URL}/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE data lines from start through a final result event."""
        job_id = _start(client)

        with client.stream("GET", f"{URL}/{job_id}/stream") as r:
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
        # The frontend hook reads the job's return value from data.result.
        assert events[-1]["data"]["result"]["stats"]["items_found"] == 1

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        assert client.get(f"{URL}/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an .xlsx attachment named after the job."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"{URL}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f'filename="canvas_string_search_{job_id[:8]}.xlsx"' in cd

    def test_workbook_has_one_sheet_with_friendly_headers_and_row(self, client, stub_work, registry):
        """The workbook's single sheet has readable headers and one line per match."""
        job_id = _start(client)
        wait_for_job(registry, job_id)

        wb = load_workbook(io.BytesIO(client.get(f"{URL}/{job_id}/download").content))
        assert wb.sheetnames == ["String Search Results"]
        values = list(wb["String Search Results"].iter_rows(values_only=True))
        assert values[0] == (
            "Course SIS ID", "Canvas Course ID", "Item Name", "Item Type",
            "Item URL", "Search Term", "Found In", "Occurrences",
        )
        assert values[1] == (
            "ETH-101", 42, "Syllabus", "Page",
            "https://canvas.test/courses/42/pages/syllabus", "ohiolink", "Description", 1,
        )
        assert len(values) == 2

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no matches still downloads a workbook with just the header row."""
        async def empty_stub(job, request_data, *, canvas):
            """Fake run_string_search that finds nothing."""
            return {
                "rows": [], "stats": {
                    "search_type": "string", "search_terms": ["x"],
                    "courses_requested": 1, "courses_found": 0,
                    "courses_not_found": ["ETH-101"], "courses_failed": [], "items_found": 0,
                }, "metrics": {},
            }

        monkeypatch.setattr("tools.canvas_string_search.routes.run_string_search", empty_stub)

        job_id = _start(client)
        wait_for_job(registry, job_id)

        response = client.get(f"{URL}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        values = list(load_workbook(io.BytesIO(response.content)).active.iter_rows(values_only=True))
        assert len(values) == 1
        assert values[0][0] == "Course SIS ID"

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        assert client.get(f"{URL}/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, hanging_work, registry):
        """Downloading a job still running is a 409."""
        job_id = _start(client)
        try:
            assert client.get(f"{URL}/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()
