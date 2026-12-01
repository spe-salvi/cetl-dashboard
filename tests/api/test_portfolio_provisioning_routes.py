"""Tests for the portfolio_provisioning router — endpoint contracts, not resolution logic (covered in tools/portfolio_provisioning/tests/unit)."""

from __future__ import annotations

import asyncio
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tests.api.conftest import wait_for_job

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def registry():
    """A fresh job registry per test."""
    return JobRegistry()


@pytest.fixture
def client(registry):
    """TestClient with the registry injected and a dummy Canvas (routes under test never reach it)."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _fake_canvas(handler) -> CanvasClient:
    """A real CanvasClient whose requests are answered by `handler`, for end-to-end /single tests."""
    return CanvasClient(
        base_url="https://canvas.test", token="t",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _make_upload(rows, headers=("Professor", "Department")):
    """Build an in-memory xlsx upload with the given header and rows."""
    wb = Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _post_batch(client, rows=(("John Smith", "History"),), **data):
    """POST a batch upload with the given rows and form fields."""
    return client.post(
        "/api/portfolio_provisioning",
        files={"file": ("input.xlsx", _make_upload([list(r) for r in rows]), XLSX)},
        data=data,
    )


def _capture_batch(monkeypatch, result=None):
    """Replace the batch orchestrator with a fake that records its arguments and returns `result`."""
    captured = {}

    async def fake_run_batch(job, requests, dry_run, skipped, *, canvas):
        """Record what the route passed in and return a canned result."""
        captured.update(requests=requests, dry_run=dry_run, skipped=skipped)
        job.emit("start", total=len(requests))
        return result or {
            "rows": [], "skipped": skipped, "report_rows": [],
            "stats": {"dry_run": dry_run, "total": len(requests), "succeeded": 0,
                      "needs_review": 0, "failed": 0, "skipped": len(skipped)},
        }

    monkeypatch.setattr("tools.portfolio_provisioning.routes.run_portfolio_provisioning_batch", fake_run_batch)
    return captured


def _hanging_batch(monkeypatch):
    """Replace the batch orchestrator with one that runs until cancelled."""
    async def fake_run_batch(job, requests, dry_run, skipped, *, canvas):
        """Sleep 'forever' so the job stays RUNNING."""
        await asyncio.sleep(3600)

    monkeypatch.setattr("tools.portfolio_provisioning.routes.run_portfolio_provisioning_batch", fake_run_batch)


SUCCESS_RESULT = {
    "rows": [{
        "professor_query": "John Smith", "department_query": "History", "status": "success",
        "resolved_user": "John Smith", "resolved_department": "History",
        "course_code": "P-jsmith", "course_id": 999, "error": None,
        "candidates": [], "candidate_ids": [], "ambiguous_field": None,
    }],
    "skipped": ["Row 3: blank Department"],
    "stats": {"dry_run": False, "total": 1, "succeeded": 1, "needs_review": 0, "failed": 0, "skipped": 1},
    "report_rows": [{
        "professor_query": "John Smith", "department_query": "History", "status": "success",
        "resolved_user": "John Smith", "resolved_department": "History",
        "course_code": "P-jsmith", "course_id": 999, "detail": "",
    }],
}


class TestSingle:
    def test_success(self, client, monkeypatch):
        """A resolved single hire returns status success with the course code."""
        async def fake_provision_one(self, request, dry_run):
            """Return a successful result without touching Canvas."""
            from tools.portfolio_provisioning.models import ProvisionResult, SubAccount, UserCandidate
            return ProvisionResult(
                request=request,
                user=UserCandidate(id=1, name="John Smith", email="j@x.edu", login_id="jsmith", sis_user_id=None),
                sub_account=SubAccount(id=5, name="History", parent_account_id=1),
                course_code="P-jsmith", success=True,
            )

        monkeypatch.setattr(
            "tools.portfolio_provisioning.service.ProvisioningService.provision_one", fake_provision_one,
        )
        response = client.post(
            "/api/portfolio_provisioning/single",
            json={"professor": "John Smith", "department": "History", "dry_run": True},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "success"
        assert body["course_code"] == "P-jsmith"
        assert body["resolved_department"] == "History"

    def test_dry_run_defaults_to_true(self, client, monkeypatch):
        """Omitting dry_run from the body runs a dry run, never a live write."""
        seen = {}

        async def fake_provision_one(self, request, dry_run):
            """Record the dry_run flag the route passed."""
            from tools.portfolio_provisioning.models import ProvisionResult
            seen["dry_run"] = dry_run
            return ProvisionResult(request=request, success=True)

        monkeypatch.setattr(
            "tools.portfolio_provisioning.service.ProvisioningService.provision_one", fake_provision_one,
        )
        client.post("/api/portfolio_provisioning/single", json={"professor": "a", "department": "b"})
        assert seen["dry_run"] is True

    def test_ambiguous_professor(self, client, monkeypatch):
        """An ambiguous professor returns ambiguous_professor with id/label candidates, not an HTTP error."""
        async def fake_provision_one(self, request, dry_run):
            """Return a needs-review result with no user resolved."""
            from tools.portfolio_provisioning.models import ProvisionResult
            return ProvisionResult(
                request=request, needs_review=True, error="ambiguous",
                candidates=["A", "B"], candidate_ids=[1, 2],
            )

        monkeypatch.setattr(
            "tools.portfolio_provisioning.service.ProvisioningService.provision_one", fake_provision_one,
        )
        response = client.post(
            "/api/portfolio_provisioning/single",
            json={"professor": "Smith", "department": "History"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ambiguous_professor"
        assert body["candidates"] == [{"label": "A", "id": 1}, {"label": "B", "id": 2}]

    def test_ambiguous_department(self, client, monkeypatch):
        """With the professor resolved but the department ambiguous, status is ambiguous_department."""
        async def fake_provision_one(self, request, dry_run):
            """Return a needs-review result with the user already resolved."""
            from tools.portfolio_provisioning.models import ProvisionResult, UserCandidate
            return ProvisionResult(
                request=request, needs_review=True, error="ambiguous",
                user=UserCandidate(id=1, name="J", email=None, login_id="j", sis_user_id=None),
                candidates=["Theology", "Theology"], candidate_ids=[7, 8],
            )

        monkeypatch.setattr(
            "tools.portfolio_provisioning.service.ProvisioningService.provision_one", fake_provision_one,
        )
        body = client.post(
            "/api/portfolio_provisioning/single", json={"professor": "j", "department": "Theology"},
        ).json()
        assert body["status"] == "ambiguous_department"
        assert [c["id"] for c in body["candidates"]] == [7, 8]

    def test_missing_fields_returns_422(self, client):
        """A body without a department is rejected by validation."""
        response = client.post("/api/portfolio_provisioning/single", json={"professor": "John"})
        assert response.status_code == 422

    def test_override_outside_portfolio_tree_fails_without_writing(self, client):
        """End to end: a sub-account override outside the portfolio tree returns failed and sends no POST."""
        posts = []

        def handler(request):
            """Fake Canvas with one user and one portfolio department."""
            if request.method == "POST":
                posts.append(request.url.path)
                return httpx.Response(200, json={"id": 1})
            if request.url.path.endswith("/sub_accounts"):
                return httpx.Response(200, json=[{"id": 5, "name": "History"}])
            return httpx.Response(200, json=[{"id": 100, "name": "J", "login_id": "j"}])

        app.dependency_overrides[get_canvas] = lambda: _fake_canvas(handler)
        body = client.post("/api/portfolio_provisioning/single", json={
            "professor": "j", "department": "x", "dry_run": False, "sub_account_id_override": 1,
        }).json()
        assert body["status"] == "failed"
        assert "not inside the portfolio account tree" in body["error"]
        assert posts == []

    def test_candidate_with_null_name_does_not_500(self, client):
        """End to end: Canvas users with null names still produce a valid ambiguous response."""
        def handler(request):
            """Two search hits, one of them nameless."""
            if request.url.path.endswith("/sub_accounts"):
                return httpx.Response(200, json=[{"id": 5, "name": "History"}])
            return httpx.Response(200, json=[
                {"id": 100, "name": None, "login_id": "a"},
                {"id": 101, "name": "B", "login_id": "b"},
            ])

        app.dependency_overrides[get_canvas] = lambda: _fake_canvas(handler)
        response = client.post("/api/portfolio_provisioning/single", json={"professor": "x", "department": "History"})
        assert response.status_code == 200
        assert response.json()["candidates"][0]["label"] == "Canvas user 100 (a)"


class TestBatchUpload:
    def test_valid_upload_starts_job(self, client, monkeypatch, registry):
        """A valid sheet returns 202 with a job ID; the snapshot collapses rows to row_count."""
        _capture_batch(monkeypatch)
        response = _post_batch(client, dry_run="true")
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        wait_for_job(registry, job_id)
        result = client.get(f"/api/portfolio_provisioning/{job_id}").json()["result"]
        assert result["row_count"] == 0
        assert "report_rows" not in result

    def test_dry_run_defaults_to_true_when_form_field_omitted(self, client, monkeypatch, registry):
        """An upload without a dry_run field is processed as a dry run."""
        captured = _capture_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        wait_for_job(registry, job_id)
        assert captured["dry_run"] is True

    def test_dry_run_false_is_passed_through(self, client, monkeypatch, registry):
        """dry_run=false in the form reaches the orchestrator as False (a live run)."""
        captured = _capture_batch(monkeypatch)
        job_id = _post_batch(client, dry_run="false").json()["job_id"]
        wait_for_job(registry, job_id)
        assert captured["dry_run"] is False

    def test_id_modes_and_skipped_rows_reach_orchestrator(self, client, monkeypatch, registry):
        """professor_mode/department_mode=id turn cells into overrides, and blank rows arrive as skipped."""
        captured = _capture_batch(monkeypatch)
        job_id = _post_batch(
            client, rows=((100, 5), ("x", None)), professor_mode="id", department_mode="id",
        ).json()["job_id"]
        wait_for_job(registry, job_id)
        [req] = captured["requests"]
        assert (req.user_id_override, req.sub_account_id_override) == (100, 5)
        assert captured["skipped"] == ["Row 3: blank Department"]

    def test_invalid_mode_returns_422(self, client, monkeypatch):
        """An unknown professor_mode is rejected instead of silently falling back to search."""
        _capture_batch(monkeypatch)
        response = _post_batch(client, professor_mode="ID")
        assert response.status_code == 422
        assert "professor_mode" in response.json()["detail"]

    def test_non_xlsx_file_returns_422(self, client):
        """A file that isn't an xlsx is a 422 with a readable message, not a 500."""
        response = client.post(
            "/api/portfolio_provisioning",
            files={"file": ("input.csv", io.BytesIO(b"Professor,Department\n"), "text/csv")},
        )
        assert response.status_code == 422
        assert "Excel" in response.json()["detail"]

    def test_missing_file_returns_422(self, client):
        """Submitting the form with no file is a validation error."""
        response = client.post("/api/portfolio_provisioning", data={"dry_run": "true"})
        assert response.status_code == 422

    def test_missing_columns_returns_422(self, client):
        """A sheet without Professor/Department headers is rejected before any job starts."""
        upload = _make_upload([["John Smith", "History"]], headers=("Name", "Dept"))
        response = client.post(
            "/api/portfolio_provisioning",
            files={"file": ("input.xlsx", upload, XLSX)},
        )
        assert response.status_code == 422
        assert "missing required column" in response.json()["detail"]

    def test_rows_skipped_and_download_after_completion(self, client, monkeypatch, registry):
        """After success, /rows, /skipped and /download return the job's data."""
        _capture_batch(monkeypatch, SUCCESS_RESULT)
        job_id = _post_batch(client).json()["job_id"]
        wait_for_job(registry, job_id)

        rows_resp = client.get(f"/api/portfolio_provisioning/{job_id}/rows")
        assert rows_resp.status_code == 200
        assert rows_resp.json()[0]["course_code"] == "P-jsmith"

        skipped_resp = client.get(f"/api/portfolio_provisioning/{job_id}/skipped")
        assert skipped_resp.status_code == 200
        assert skipped_resp.json() == ["Row 3: blank Department"]

        download_resp = client.get(f"/api/portfolio_provisioning/{job_id}/download")
        assert download_resp.status_code == 200
        assert download_resp.headers["content-type"] == XLSX
        assert download_resp.headers["content-disposition"] == (
            f'attachment; filename="portfolio_provisioning_{job_id[:8]}.xlsx"'
        )
        ws = load_workbook(io.BytesIO(download_resp.content)).active
        assert [c.value for c in ws[2]][:7] == ["John Smith", "History", "success", "John Smith", "History", "P-jsmith", 999]

    def test_download_with_no_rows_is_header_only_workbook(self, client, monkeypatch, registry):
        """A completed job with no rows still downloads a valid xlsx with just the header row."""
        _capture_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        wait_for_job(registry, job_id)
        resp = client.get(f"/api/portfolio_provisioning/{job_id}/download")
        assert load_workbook(io.BytesIO(resp.content)).active.max_row == 1

    def test_stream_emits_sse_data_lines_ending_in_result(self, client, monkeypatch, registry):
        """The stream endpoint frames each event as `data: <json>` and ends with the result event."""
        _capture_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        resp = client.get(f"/api/portfolio_provisioning/{job_id}/stream")
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[len("data: "):]) for line in resp.text.splitlines() if line.startswith("data: ")]
        assert [e["type"] for e in events] == ["start", "result"]
        assert events[-1]["data"]["result"]["stats"]["total"] == 1


class TestJobLookups:
    @pytest.mark.parametrize("suffix", ["", "/stream", "/rows", "/skipped", "/download"])
    def test_unknown_job_returns_404(self, client, suffix):
        """Every job endpoint returns 404 for an ID the registry doesn't know."""
        assert client.get(f"/api/portfolio_provisioning/no-such-id{suffix}").status_code == 404

    def test_cancel_unknown_job_returns_404(self, client):
        """Cancelling an unknown job is a 404."""
        assert client.delete("/api/portfolio_provisioning/no-such-id").status_code == 404

    @pytest.mark.parametrize("suffix", ["/rows", "/skipped", "/download"])
    def test_results_of_running_job_return_409(self, client, monkeypatch, registry, suffix):
        """Result endpoints refuse with 409 while the job is still running."""
        _hanging_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        try:
            response = client.get(f"/api/portfolio_provisioning/{job_id}{suffix}")
            assert response.status_code == 409
            assert "not complete" in response.json()["detail"]
        finally:
            client.delete(f"/api/portfolio_provisioning/{job_id}")
            wait_for_job(registry, job_id)

    def test_cancel_running_job_marks_it_cancelled(self, client, monkeypatch, registry):
        """DELETE on a running job cancels it and the job ends CANCELLED."""
        _hanging_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        response = client.delete(f"/api/portfolio_provisioning/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED

    def test_cancel_finished_job_returns_409(self, client, monkeypatch, registry):
        """A job that already finished can't be cancelled."""
        _capture_batch(monkeypatch)
        job_id = _post_batch(client).json()["job_id"]
        wait_for_job(registry, job_id)
        assert client.delete(f"/api/portfolio_provisioning/{job_id}").status_code == 409

    def test_results_of_failed_job_return_409(self, client, monkeypatch, registry):
        """If the batch job itself crashed, /rows reports 409 with the failed status."""
        async def boom(job, requests, dry_run, skipped, *, canvas):
            """Fail the whole job."""
            raise RuntimeError("boom")

        monkeypatch.setattr("tools.portfolio_provisioning.routes.run_portfolio_provisioning_batch", boom)
        job_id = _post_batch(client).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/portfolio_provisioning/{job_id}/rows")
        assert response.status_code == 409
        assert "failed" in response.json()["detail"]
