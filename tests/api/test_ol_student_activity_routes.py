"""Tests for the ol_student_activity router — endpoint contracts, not report logic."""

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
from tools.ol_student_activity.exceptions import TermResolutionError


@pytest.fixture
def registry():
    """A fresh JobRegistry per test, injected into the app."""
    return JobRegistry()


def _stub_row(level="undergrad", failing=False, name="Doe, Jane"):
    """One report row shaped like orchestration's output."""
    return {
        "sortable_name": name, "sis_user_id": "j1", "email": "j@x.com",
        "sis_course_id": "202530-THE-101-OL-A", "course_name": "Intro Theology",
        "current_score": 45.0 if failing else 95.0, "failing": failing,
        "missing": 2, "late": 1, "page_views": 12, "participations": 3,
        "last_pageview": "2026-01-01", "last_participation": None, "level": level,
    }


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real pipeline with one that returns a single failing undergrad row and one exclusion."""
    async def _stub(job, request_data, *, canvas):
        """Fake run: emit 'start' and return a canned result."""
        job.emit("start", message="Resolving enrollment term...")
        await asyncio.sleep(0)
        return {
            "rows": [_stub_row(failing=True)],
            "exclusions": [{
                "sis_course_id": "202530-THE-101-OL-A", "course_name": "Intro Theology",
                "assignment_name": "Syllabus Quiz", "total_students": 5,
            }],
            "stats": {
                "term_id": 1, "term_name": "Fall 2026",
                "level_filter": request_data.get("level", "both"),
                "search_term": "-OL-", "failing_threshold": 60.0,
                "row_count": 1, "counts_by_level": {"undergrad": 1},
                "failing_count": 1, "excluded_assignment_count": 1,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.ol_student_activity.routes.run_ol_student_activity", _stub)
    return _stub


@pytest.fixture
def hang_work(monkeypatch):
    """Replace the pipeline with one that never finishes on its own (for 409 / cancel tests)."""
    async def _hang(job, request_data, *, canvas):
        """Fake run that sleeps until cancelled."""
        await asyncio.sleep(10)
        return {"rows": [], "exclusions": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.ol_student_activity.routes.run_ol_student_activity", _hang)
    return _hang


@pytest.fixture
def failing_work(monkeypatch):
    """Replace the pipeline with one that fails term resolution."""
    async def _fail(job, request_data, *, canvas):
        """Fake run that raises like an unknown term id would."""
        raise TermResolutionError("No enrollment term found with id 999")

    monkeypatch.setattr("tools.ol_student_activity.routes.run_ol_student_activity", _fail)
    return _fail


def _use_rows(monkeypatch, rows, exclusions=()):
    """Patch the pipeline to return the given rows/exclusions (for download content tests)."""
    async def _stub(job, request_data, *, canvas):
        """Fake run returning the caller's rows."""
        return {"rows": list(rows), "exclusions": list(exclusions), "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.ol_student_activity.routes.run_ol_student_activity", _stub)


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
    job_id = client.post(
        "/api/ol_student_activity", json=body or {"term_id": 1, "level": "undergrad"},
    ).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


def _download_workbook(client, job_id) -> openpyxl.Workbook:
    """Fetch the job's xlsx and open it with openpyxl."""
    response = client.get(f"/api/ol_student_activity/{job_id}/download")
    assert response.status_code == 200
    return openpyxl.load_workbook(io.BytesIO(response.content))


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A term id plus level is accepted and returns a job id."""
        response = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "level": "undergrad"},
        )
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_neither_term_id_nor_term_name_returns_422(self, client, stub_work):
        """A term is required."""
        response = client.post("/api/ol_student_activity", json={"level": "undergrad"})
        assert response.status_code == 422

    def test_both_term_id_and_term_name_returns_422(self, client, stub_work):
        """Only one of term_id / term_name may be given."""
        response = client.post(
            "/api/ol_student_activity",
            json={"term_id": 1, "term_name": "Fall 2026", "level": "undergrad"},
        )
        assert response.status_code == 422

    def test_invalid_level_returns_422(self, client, stub_work):
        """Level must be undergrad, grad or both."""
        response = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "level": "postdoc"},
        )
        assert response.status_code == 422

    def test_422_detail_is_a_list_of_messages(self, client, stub_work):
        """Validation errors come back as Pydantic's list of {msg} objects (the frontend joins them)."""
        detail = client.post("/api/ol_student_activity", json={"level": "undergrad"}).json()["detail"]
        assert isinstance(detail, list)
        assert "Provide exactly one of term_id or term_name" in detail[0]["msg"]

    def test_default_level_is_both(self, client, stub_work, registry):
        """Omitting level runs both undergrad and grad."""
        job_id = _start_and_wait(client, registry, {"term_id": 1})
        assert registry.get(job_id).result["stats"]["level_filter"] == "both"

    def test_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Concurrency is capped at 50."""
        response = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "concurrency": 999},
        )
        assert response.status_code == 422

    def test_submission_concurrency_out_of_range_returns_422(self, client, stub_work):
        """Submission concurrency is capped at 20."""
        response = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "submission_concurrency": 21},
        )
        assert response.status_code == 422

    def test_failing_threshold_above_100_returns_422(self, client, stub_work):
        """The failing threshold is a percentage (0-100)."""
        response = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "failing_threshold": 101},
        )
        assert response.status_code == 422

    def test_term_name_accepted(self, client, stub_work):
        """A term name alone is accepted."""
        response = client.post(
            "/api/ol_student_activity", json={"term_name": "Fall 2026", "level": "grad"},
        )
        assert response.status_code == 202


class TestListTerms:
    def test_returns_terms(self, client, monkeypatch, registry):
        """Terms from the default account come back as id/name/start/end."""
        seen: list[str] = []
        canvas = _canvas_returning(
            [{"id": 1, "name": "Fall 2026", "start_at": "2026-08-01T00:00:00Z"}], seen,
        )
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        response = client.get("/api/ol_student_activity/terms")
        assert response.status_code == 200
        assert response.json() == [
            {"id": 1, "name": "Fall 2026", "start_at": "2026-08-01T00:00:00Z", "end_at": None},
        ]
        assert seen[0] == "/api/v1/accounts/1/terms"

    def test_account_id_query_param_overrides_default(self, client, monkeypatch):
        """?account_id= lists that account's terms instead of CANVAS_ACCOUNT_ID's."""
        seen: list[str] = []
        canvas = _canvas_returning([], seen)
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        assert client.get("/api/ol_student_activity/terms?account_id=55").status_code == 200
        assert seen == ["/api/v1/accounts/55/terms"]

    def test_nameless_term_falls_back_to_id(self, client, monkeypatch):
        """A term with no name is labelled with its id so the dropdown isn't blank."""
        canvas = _canvas_returning([{"id": 9}])
        app.dependency_overrides[get_canvas] = lambda: canvas
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")

        assert client.get("/api/ol_student_activity/terms").json()[0]["name"] == "9"


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/ol_student_activity/no-such-id")
        assert response.status_code == 404

    def test_rows_and_exclusions_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with a count and drops exclusions."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"/api/ol_student_activity/{job_id}")
        result = response.json()["result"]
        assert "rows" not in result
        assert "exclusions" not in result
        assert result["row_count"] == 1
        assert result["stats"]["term_name"] == "Fall 2026"

    def test_failed_job_reports_error(self, client, failing_work, registry):
        """A failed run shows status 'failed' and the error message."""
        job_id = _start_and_wait(client, registry)
        snap = client.get(f"/api/ol_student_activity/{job_id}").json()
        assert snap["status"] == "failed"
        assert "999" in snap["error"]


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job returns its row list."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"/api/ol_student_activity/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["sortable_name"] == "Doe, Jane"

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Asking for rows while the job is still running is a 409."""
        job_id = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "level": "undergrad"},
        ).json()["job_id"]
        try:
            response = client.get(f"/api/ol_student_activity/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for a job id that doesn't exist is a 404."""
        assert client.get("/api/ol_student_activity/no-such-id/rows").status_code == 404

    def test_failed_job_returns_409(self, client, failing_work, registry):
        """A job that failed has no rows to give: 409 naming the status."""
        job_id = _start_and_wait(client, registry)
        response = client.get(f"/api/ol_student_activity/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]

    def test_row_fields_match_response_model(self, client, stub_work, registry):
        """Rows come back with every ActivityRowResponse field, including level and failing."""
        job_id = _start_and_wait(client, registry)
        row = client.get(f"/api/ol_student_activity/{job_id}/rows").json()[0]
        assert row["level"] == "undergrad"
        assert row["failing"] is True
        assert row["last_participation"] is None


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete("/api/ol_student_activity/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start_and_wait(client, registry)
        response = client.delete(f"/api/ol_student_activity/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, hang_work, registry):
        """Cancelling a running job succeeds and the job ends CANCELLED."""
        job_id = client.post("/api/ol_student_activity", json={"term_id": 1}).json()["job_id"]
        response = client.delete(f"/api/ol_student_activity/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream sends SSE 'data:' lines ending in a result event carrying the job's return value."""
        job_id = client.post(
            "/api/ol_student_activity", json={"term_id": 1, "level": "undergrad"},
        ).json()["job_id"]

        with client.stream("GET", f"/api/ol_student_activity/{job_id}/stream") as r:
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
        assert events[-1]["data"]["result"]["stats"]["term_name"] == "Fall 2026"

    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        assert client.get("/api/ol_student_activity/no-such-id/stream").status_code == 404


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """The download is an xlsx attachment named after the job."""
        job_id = _start_and_wait(client, registry)

        response = client.get(f"/api/ol_student_activity/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f"ol_student_activity_{job_id[:8]}.xlsx" in cd

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading an unknown job is a 404."""
        assert client.get("/api/ol_student_activity/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, hang_work, registry):
        """Downloading a still-running job is a 409."""
        job_id = client.post("/api/ol_student_activity", json={"term_id": 1}).json()["job_id"]
        try:
            assert client.get(f"/api/ol_student_activity/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_workbook_has_level_sheets_and_headers(self, client, stub_work, registry):
        """Rows land on UndergradActivity with friendly headers; exclusions get their own sheet."""
        wb = _download_workbook(client, _start_and_wait(client, registry))

        assert wb.sheetnames == ["UndergradActivity", "GradActivity", "FilteredAssignments"]
        ug = wb["UndergradActivity"]
        headers = [c.value for c in ug[1]]
        assert headers == [
            "Name", "SIS User ID", "Email", "SIS Course ID", "Course Name", "Current Score",
            "Missing", "Late", "Page Views", "Participations", "Last Page View", "Last Participation",
        ]
        assert [c.value for c in ug[2]][:6] == [
            "Doe, Jane", "j1", "j@x.com", "202530-THE-101-OL-A", "Intro Theology", 45,
        ]
        assert wb["GradActivity"].max_row == 1  # header only

        fa = wb["FilteredAssignments"]
        assert [c.value for c in fa[1]] == ["SIS Course ID", "Course Name", "Assignment", "Total Students"]
        assert [c.value for c in fa[2]] == ["202530-THE-101-OL-A", "Intro Theology", "Syllabus Quiz", 5]

    def test_failing_score_cell_highlighted_red(self, client, registry, monkeypatch):
        """A failing student's score cell gets the red fill; a passing one doesn't."""
        _use_rows(monkeypatch, [_stub_row(failing=True, name="A"), _stub_row(failing=False, name="B")])
        ws = _download_workbook(client, _start_and_wait(client, registry))["UndergradActivity"]

        score_col = 6
        assert ws.cell(row=2, column=score_col).fill.fgColor.rgb.endswith("FFCCCC")
        assert not str(ws.cell(row=3, column=score_col).fill.fgColor.rgb).endswith("FFCCCC")

    def test_grad_rows_go_to_grad_sheet(self, client, registry, monkeypatch):
        """Rows are split by their level field."""
        _use_rows(monkeypatch, [_stub_row(level="grad", name="Grad, G"), _stub_row(name="Ug, U")])
        wb = _download_workbook(client, _start_and_wait(client, registry))
        assert wb["GradActivity"]["A2"].value == "Grad, G"
        assert wb["UndergradActivity"]["A2"].value == "Ug, U"
        assert wb["UndergradActivity"].max_row == 2

    def test_no_exclusions_omits_filtered_sheet(self, client, registry, monkeypatch):
        """Without excluded assignments there's no FilteredAssignments sheet."""
        _use_rows(monkeypatch, [_stub_row()])
        wb = _download_workbook(client, _start_and_wait(client, registry))
        assert wb.sheetnames == ["UndergradActivity", "GradActivity"]

    def test_download_with_empty_rows(self, client, registry, monkeypatch):
        """A run with no rows still downloads a valid workbook with header-only sheets."""
        _use_rows(monkeypatch, [])
        wb = _download_workbook(client, _start_and_wait(client, registry))
        assert wb["UndergradActivity"].max_row == 1
        assert wb["UndergradActivity"]["A1"].value == "Name"

    def test_unicode_names_round_trip(self, client, registry, monkeypatch):
        """Accented names survive the xlsx write."""
        _use_rows(monkeypatch, [_stub_row(name="Muñoz, José")])
        wb = _download_workbook(client, _start_and_wait(client, registry))
        assert wb["UndergradActivity"]["A2"].value == "Muñoz, José"

