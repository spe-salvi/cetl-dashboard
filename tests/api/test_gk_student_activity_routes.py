"""Tests for the gk_student_activity router — endpoint contracts, not report logic."""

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
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry
from tools.gk_student_activity.exceptions import TermResolutionError

API = "/api/gk_student_activity"


@pytest.fixture(autouse=True)
def parents_data_dir(tmp_path, monkeypatch):
    """Keep the stored parent email file in a per-test temp folder."""
    monkeypatch.setattr("tools.gk_student_activity.parents.DATA_DIR", tmp_path / "gk_student_activity")


@pytest.fixture
def registry():
    """A fresh JobRegistry per test, injected into the app."""
    return JobRegistry()


def _stub_row(name="Doe, Jane"):
    """One report row shaped like orchestration's output."""
    return {
        "sortable_name": name, "sis_user_id": "j1", "email": "j@x.com",
        "sis_course_id": "202710-THE-101-GK-A", "course_name": "Intro Theology",
        "mom_email": "mom@x.com", "dad_email": "", "guardian_email": "",
    }


def _use_rows(monkeypatch, rows):
    """Patch the pipeline to emit 'start' and return the given rows."""
    async def _stub(job, request_data, *, canvas):
        """Fake run returning the caller's rows."""
        job.emit("start", message="Resolving enrollment term...")
        await asyncio.sleep(0)
        return {
            "rows": list(rows),
            "stats": {"term_id": 1, "term_name": "Spring 2027", "row_count": len(rows)},
            "metrics": {},
        }

    monkeypatch.setattr("tools.gk_student_activity.routes.run_gk_student_activity", _stub)


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real pipeline with one that returns a single row."""
    _use_rows(monkeypatch, [_stub_row()])


@pytest.fixture
def hang_work(monkeypatch):
    """Replace the pipeline with one that never finishes on its own (for 409 / cancel tests)."""
    async def _hang(job, request_data, *, canvas):
        """Fake run that sleeps until cancelled."""
        await asyncio.sleep(10)
        return {"rows": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.gk_student_activity.routes.run_gk_student_activity", _hang)


@pytest.fixture
def failing_work(monkeypatch):
    """Replace the pipeline with one that fails term resolution."""
    async def _fail(job, request_data, *, canvas):
        """Fake run that raises like an unknown term id would."""
        raise TermResolutionError("No enrollment term found with id 999")

    monkeypatch.setattr("tools.gk_student_activity.routes.run_gk_student_activity", _fail)


def _canvas_returning(payload, seen=None):
    """A real CanvasClient over a mock transport that answers every request with ``payload``."""
    def handler(request):
        """Record the request path and return the canned JSON."""
        if seen is not None:
            seen.append(request.url.path)
        return httpx.Response(200, json=payload)

    return CanvasClient(
        base_url="https://canvas.test", token="tok",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


@pytest.fixture
def client(registry):
    """TestClient with the registry injected and Canvas stubbed out; runs the app lifespan."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start_and_wait(client, registry, body=None) -> str:
    """POST a run, wait for the job to finish, and return its id."""
    job_id = client.post(API, json=body or {"term_id": 1}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


def _download_workbook(client, job_id) -> openpyxl.Workbook:
    """Fetch the job's xlsx and open it with openpyxl."""
    response = client.get(f"{API}/{job_id}/download")
    assert response.status_code == 200
    return openpyxl.load_workbook(io.BytesIO(response.content))


class TestPostValidation:
    def test_term_id_or_name_accepted(self, client, stub_work):
        """A term id, or a term name, is accepted and returns a job id."""
        assert client.post(API, json={"term_id": 1}).status_code == 202
        assert client.post(API, json={"term_name": "Spring 2027"}).status_code == 202

    def test_term_required_with_message(self, client, stub_work):
        """No term is a 422 whose detail is Pydantic's list of {msg} objects."""
        response = client.post(API, json={})
        assert response.status_code == 422
        assert "Provide exactly one of term_id or term_name" in response.json()["detail"][0]["msg"]

    def test_both_term_id_and_name_returns_422(self, client, stub_work):
        """Only one of term_id / term_name may be given."""
        assert client.post(API, json={"term_id": 1, "term_name": "Spring 2027"}).status_code == 422

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency is 1-50."""
        assert client.post(API, json={"term_id": 1, "concurrency": 51}).status_code == 422
        assert client.post(API, json={"term_id": 1, "concurrency": 0}).status_code == 422


class TestListTerms:
    def test_returns_only_spring_terms_newest_first(self, client, monkeypatch):
        """Only spring terms come back, newest first, from the default account."""
        seen: list[str] = []
        canvas = _canvas_returning([
            {"id": 1, "name": "Spring 2026", "start_at": "2026-01-10T00:00:00Z"},
            {"id": 2, "name": "Fall 2026", "start_at": "2026-08-20T00:00:00Z"},
            {"id": 3, "name": "Spring 2027", "start_at": "2027-01-10T00:00:00Z"},
        ], seen)
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        response = client.get(f"{API}/terms")
        assert response.status_code == 200
        assert response.json() == [
            {"id": 3, "name": "Spring 2027", "start_at": "2027-01-10T00:00:00Z", "end_at": None},
            {"id": 1, "name": "Spring 2026", "start_at": "2026-01-10T00:00:00Z", "end_at": None},
        ]
        assert seen[0] == "/api/v1/accounts/1/terms"

    def test_account_id_query_param_overrides_default(self, client, monkeypatch):
        """?account_id= lists that account's terms instead of CANVAS_ACCOUNT_ID's."""
        seen: list[str] = []
        app.dependency_overrides[get_canvas] = lambda: _canvas_returning([], seen)
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        assert client.get(f"{API}/terms?account_id=55").status_code == 200
        assert seen == ["/api/v1/accounts/55/terms"]


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        assert client.get(f"{API}/no-such-id").status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with a count."""
        job_id = _start_and_wait(client, registry)
        result = client.get(f"{API}/{job_id}").json()["result"]
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["term_name"] == "Spring 2027"

    def test_failed_job_reports_error(self, client, failing_work, registry):
        """A failed run shows status 'failed' and the error message."""
        job_id = _start_and_wait(client, registry)
        snap = client.get(f"{API}/{job_id}").json()
        assert snap["status"] == "failed"
        assert "999" in snap["error"]


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job returns its rows with every response-model field."""
        job_id = _start_and_wait(client, registry)
        response = client.get(f"{API}/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == [_stub_row()]

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Asking for rows while the job is still running is a 409."""
        job_id = client.post(API, json={"term_id": 1}).json()["job_id"]
        try:
            assert client.get(f"{API}/{job_id}/rows").status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_failed_job_returns_409(self, client, failing_work, registry):
        """A job that failed has no rows to give: 409 naming the status."""
        job_id = _start_and_wait(client, registry)
        response = client.get(f"{API}/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for a job id that doesn't exist is a 404."""
        assert client.get(f"{API}/no-such-id/rows").status_code == 404


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        assert client.delete(f"{API}/no-such-id").status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start_and_wait(client, registry)
        assert client.delete(f"{API}/{job_id}").status_code == 409

    def test_running_job_is_cancelled(self, client, hang_work, registry):
        """Cancelling a running job succeeds and the job ends CANCELLED."""
        job_id = client.post(API, json={"term_id": 1}).json()["job_id"]
        assert client.delete(f"{API}/{job_id}").status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE 'data:' lines ending in a result event carrying the job's return value."""
        job_id = client.post(API, json={"term_id": 1}).json()["job_id"]

        with client.stream("GET", f"{API}/{job_id}/stream") as r:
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
        assert events[-1]["data"]["result"]["stats"]["term_name"] == "Spring 2027"

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        assert client.get(f"{API}/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """The download is an xlsx attachment named after the job."""
        job_id = _start_and_wait(client, registry)
        response = client.get(f"{API}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f"gk_student_activity_{job_id[:8]}.xlsx" in cd

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        assert client.get(f"{API}/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Downloading a still-running job is a 409."""
        job_id = client.post(API, json={"term_id": 1}).json()["job_id"]
        try:
            assert client.get(f"{API}/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_workbook_has_one_sheet_with_headers(self, client, stub_work, registry):
        """Rows land on a single NoActivity sheet with friendly headers."""
        wb = _download_workbook(client, _start_and_wait(client, registry))
        assert wb.sheetnames == ["NoActivity"]
        ws = wb["NoActivity"]
        assert [c.value for c in ws[1]] == [
            "Name", "SIS User ID", "Email", "SIS Course ID", "Course Name",
            "Mom Email", "Dad Email", "Legal Guardian Email",
        ]
        assert [c.value for c in ws[2]][:6] == [
            "Doe, Jane", "j1", "j@x.com", "202710-THE-101-GK-A", "Intro Theology", "mom@x.com",
        ]

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no rows still downloads a valid header-only workbook."""
        _use_rows(monkeypatch, [])
        ws = _download_workbook(client, _start_and_wait(client, registry))["NoActivity"]
        assert ws.max_row == 1
        assert ws["A1"].value == "Name"

    def test_unicode_names_round_trip(self, client, registry, monkeypatch):
        """Accented names survive the xlsx write."""
        _use_rows(monkeypatch, [_stub_row(name="Muñoz, José")])
        ws = _download_workbook(client, _start_and_wait(client, registry))["NoActivity"]
        assert ws["A2"].value == "Muñoz, José"


class TestParentsFile:
    CSV = b"Email,FUS Email,Mom Email,Dad Email\n,jdoe001@student.example.edu,mom@x.com,\n"

    def test_none_stored_returns_null(self, client):
        """Before any upload the endpoint returns null."""
        assert client.get(f"{API}/parents_file").json() is None

    def test_upload_describe_delete(self, client):
        """An upload is validated, stored, described, and can be removed."""
        r = client.post(f"{API}/parents_file", files={"file": ("Slate.csv", self.CSV, "text/csv")})
        assert r.status_code == 200
        assert (r.json()["filename"], r.json()["student_count"]) == ("Slate.csv", 1)
        assert client.get(f"{API}/parents_file").json()["filename"] == "Slate.csv"
        assert client.delete(f"{API}/parents_file").json() == {"deleted": True}
        assert client.get(f"{API}/parents_file").json() is None

    def test_unusable_upload_returns_422(self, client):
        """A file without the expected columns is refused with a message."""
        r = client.post(f"{API}/parents_file", files={"file": ("x.csv", b"Name\nA\n", "text/csv")})
        assert r.status_code == 422
        assert "student email column" in r.json()["detail"]
