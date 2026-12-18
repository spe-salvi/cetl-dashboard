"""Tests for the portfolio_copy router — endpoint contracts, not copy logic (covered in tools/portfolio_copy/tests/unit)."""

from __future__ import annotations

import asyncio
import io
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry

_EMPTY_SUMMARY = {"portfolios_scanned": 0, "portfolios_not_found": 0,
                  "copies_succeeded": 0, "copies_failed": 0, "sub_accounts_failed": []}


@pytest.fixture
def registry():
    """A fresh, empty job registry for each test."""
    return JobRegistry()


@pytest.fixture
def client(registry):
    """TestClient with the registry injected and a dummy Canvas client (routes that reach Canvas stub the orchestrator)."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _stub_run(monkeypatch, rows=None, seen=None):
    """Replace run_portfolio_copy with a fake that records its arguments in `seen` and returns `rows`."""
    async def fake_run(job, profile, dry_run, emails, *, canvas, overwrite=False):
        """Record what the route passed and return a canned result."""
        if seen is not None:
            seen.update(profile=profile, dry_run=dry_run, emails=emails, overwrite=overwrite)
        return {"rows": rows or [], "summary": {"dry_run": dry_run,
                                               "profile": profile.key, **_EMPTY_SUMMARY}}

    monkeypatch.setattr("tools.portfolio_copy.routes.run_portfolio_copy", fake_run)


def _stub_hanging_run(monkeypatch):
    """Replace run_portfolio_copy with a fake that never finishes, to test running-job behavior."""
    async def fake_run(job, profile, dry_run, emails, *, canvas, overwrite=False):
        """Wait forever (until cancelled)."""
        await asyncio.sleep(3600)

    monkeypatch.setattr("tools.portfolio_copy.routes.run_portfolio_copy", fake_run)


def _wait_running(registry, job_id):
    """Block until the job has actually started running."""
    job = registry.get(job_id)
    for _ in range(200):
        if job.status.value == "running":
            return
        time.sleep(0.01)


class TestProfilesAndConfig:
    """GET /profiles."""

    def test_list_profiles(self, client):
        """Both profiles are listed."""
        response = client.get("/api/portfolio_copy/profiles")
        assert response.status_code == 200
        keys = {p["key"] for p in response.json()}
        assert keys == {"faculty_awards", "tenure_promotion"}

    def test_profiles_include_source_mode(self, client):
        """Each profile says whether it scans sub-accounts or searches by email (drives the email box)."""
        profiles = {p["key"]: p for p in client.get("/api/portfolio_copy/profiles").json()}
        assert profiles["faculty_awards"]["source_mode"] == "sub_accounts"
        assert profiles["tenure_promotion"]["source_mode"] == "search"

class TestStartRun:
    """POST /api/portfolio_copy: validation and what gets passed to the run."""

    def test_unknown_profile_returns_422(self, client):
        """An unknown profile key is rejected before any job starts."""
        response = client.post("/api/portfolio_copy", json={"profile": "nonexistent"})
        assert response.status_code == 422

    def test_missing_profile_returns_422(self, client):
        """A body without a profile is rejected."""
        assert client.post("/api/portfolio_copy", json={}).status_code == 422

    def test_search_profile_without_emails_returns_422(self, client):
        """Tenure & Promotion needs at least one email."""
        response = client.post("/api/portfolio_copy", json={"profile": "tenure_promotion"})
        assert response.status_code == 422

    def test_search_profile_with_only_blank_emails_returns_422(self, client, registry):
        """A list of blank lines counts as no emails and starts no job."""
        response = client.post("/api/portfolio_copy", json={"profile": "tenure_promotion", "emails": ["", "  "]})
        assert response.status_code == 422
        assert "at least one email" in response.json()["detail"]
        assert registry.list_jobs() == []

    def test_valid_start_returns_job_id(self, client, monkeypatch, registry):
        """A valid request returns 202 with a job id; the snapshot swaps rows for row_count."""
        _stub_run(monkeypatch)
        response = client.post("/api/portfolio_copy", json={"profile": "faculty_awards", "dry_run": True})
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        wait_for_job(registry, job_id)

        snap = client.get(f"/api/portfolio_copy/{job_id}").json()
        assert snap["status"] == "succeeded"
        assert snap["result"]["row_count"] == 0
        assert "rows" not in snap["result"]

    def test_dry_run_defaults_to_true(self, client, monkeypatch, registry):
        """Omitting dry_run starts a dry run, so a bare request never writes to Canvas."""
        seen = {}
        _stub_run(monkeypatch, seen=seen)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert seen["dry_run"] is True

    def test_execute_request_passes_dry_run_false_and_emails(self, client, monkeypatch, registry):
        """An explicit execute request reaches the run with dry_run False and the emails; a stray env is ignored."""
        seen = {}
        _stub_run(monkeypatch, seen=seen)
        job_id = client.post("/api/portfolio_copy", json={
            "profile": "tenure_promotion", "dry_run": False, "env": "test", "emails": ["a@x.edu"],
        }).json()["job_id"]
        wait_for_job(registry, job_id)
        assert (seen["dry_run"], seen["emails"]) == (False, ["a@x.edu"])
        assert "env" not in seen

    def test_failed_run_shows_error_in_snapshot(self, client, monkeypatch, registry):
        """If the run raises, the job ends failed and the snapshot carries the message."""
        async def boom(job, profile, dry_run, emails, *, canvas, overwrite=False):
            """Fail immediately."""
            raise RuntimeError("Canvas unreachable")

        monkeypatch.setattr("tools.portfolio_copy.routes.run_portfolio_copy", boom)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)
        snap = client.get(f"/api/portfolio_copy/{job_id}").json()
        assert snap["status"] == "failed"
        assert snap["error"] == "Canvas unreachable"
        assert client.get(f"/api/portfolio_copy/{job_id}/rows").status_code == 409


class TestTargetAccount:
    """The optional dest_account_id override."""

    def _start(self, client, monkeypatch, body):
        """Start a run with run_portfolio_copy stubbed; return the profile the run received."""
        seen = {}
        _stub_run(monkeypatch, seen=seen)
        response = client.post("/api/portfolio_copy", json=body)
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        # Poll through the API: the job runs on the TestClient's own event loop.
        for _ in range(100):
            if client.get(f"/api/portfolio_copy/{job_id}").json()["status"] not in ("pending", "running"):
                break
            time.sleep(0.02)
        return seen["profile"]

    def test_profiles_expose_default_target_account(self, client):
        """Each profile reports its default destination so the form can pre-fill it."""
        profiles = {p["key"]: p for p in client.get("/api/portfolio_copy/profiles").json()}
        assert profiles["faculty_awards"]["dest_sub_account_id"] == 362
        assert profiles["tenure_promotion"]["dest_sub_account_id"] == 368

    def test_target_account_overrides_profile_default(self, client, monkeypatch):
        """dest_account_id replaces the profile's destination for this run."""
        profile = self._start(client, monkeypatch, {"profile": "faculty_awards", "dest_account_id": 999})
        assert profile.dest_sub_account_id == 999
        assert profile.key == "faculty_awards"

    def test_blank_target_account_uses_profile_default(self, client, monkeypatch):
        """No dest_account_id means the profile's default destination."""
        profile = self._start(client, monkeypatch, {"profile": "faculty_awards"})
        assert profile.dest_sub_account_id == 362

    def test_override_does_not_change_the_shared_profile(self, client, monkeypatch):
        """An override applies to one run only; the module-level profile keeps its default."""
        self._start(client, monkeypatch, {"profile": "faculty_awards", "dest_account_id": 999})
        from tools.portfolio_copy.profiles import FACULTY_AWARDS
        assert FACULTY_AWARDS.dest_sub_account_id == 362

    @pytest.mark.parametrize("bad", [0, -5, "abc"])
    def test_invalid_target_account_returns_422(self, client, bad):
        """Zero, negative and non-numeric target accounts are rejected."""
        response = client.post("/api/portfolio_copy", json={"profile": "faculty_awards", "dest_account_id": bad})
        assert response.status_code == 422


class TestCodePrefix:
    """The optional code_prefix override."""

    _start = TestTargetAccount._start

    def test_profiles_expose_default_code_prefix_and_suffix(self, client):
        """Both profiles report their default P- prefix (the form pre-fills it) and their suffix."""
        profiles = {p["key"]: p for p in client.get("/api/portfolio_copy/profiles").json()}
        assert profiles["faculty_awards"]["default_code_prefix"] == "P-"
        assert profiles["faculty_awards"]["code_suffix"] == ""
        assert profiles["tenure_promotion"]["default_code_prefix"] == "P-"
        assert profiles["tenure_promotion"]["code_suffix"] == "-R"

    def test_tenure_promotion_prefix_keeps_r_suffix(self, client, monkeypatch):
        """A Tenure & Promotion prefix swaps the P- and keeps the -R code and ' R' name suffixes."""
        profile = self._start(client, monkeypatch, {
            "profile": "tenure_promotion", "emails": ["a@x.edu"], "code_prefix": "TP-",
        })
        assert profile.code_transform("P-SMITH-PORT") == "TP-SMITH-PORT-R"
        assert profile.name_transform("Smith Portfolio") == "Smith Portfolio R"

    def test_tenure_promotion_without_prefix_keeps_p(self, client, monkeypatch):
        """Without code_prefix, Tenure & Promotion keeps the P- and adds -R."""
        profile = self._start(client, monkeypatch, {"profile": "tenure_promotion", "emails": ["a@x.edu"]})
        assert profile.code_transform("P-SMITH-PORT") == "P-SMITH-PORT-R"

    def test_code_prefix_overrides_default(self, client, monkeypatch):
        """code_prefix changes the new course code for this run."""
        profile = self._start(client, monkeypatch, {"profile": "faculty_awards", "code_prefix": "FA27-"})
        assert profile.code_transform("P-SMITH-PORT") == "FA27-SMITH-PORT"
        assert profile.name_transform("Smith Portfolio") == "Smith Portfolio"

    def test_no_code_prefix_uses_default(self, client, monkeypatch):
        """Without code_prefix the source code keeps its P- prefix."""
        profile = self._start(client, monkeypatch, {"profile": "faculty_awards"})
        assert profile.code_transform("P-SMITH-PORT") == "P-SMITH-PORT"

    def test_override_does_not_change_the_shared_profile(self, client, monkeypatch):
        """A prefix override applies to one run only."""
        self._start(client, monkeypatch, {"profile": "faculty_awards", "code_prefix": "X-"})
        from tools.portfolio_copy.profiles import FACULTY_AWARDS
        assert FACULTY_AWARDS.code_transform("P-SMITH-PORT") == "P-SMITH-PORT"

    def test_prefix_on_profile_without_default_returns_422(self, client, registry, monkeypatch):
        """A profile with a fixed code format rejects a prefix, and no job starts."""
        import dataclasses
        from tools.portfolio_copy import profiles as profiles_mod
        fixed = dataclasses.replace(profiles_mod.FACULTY_AWARDS, key="fixed", default_code_prefix=None)
        monkeypatch.setitem(profiles_mod.PROFILES, "fixed", fixed)
        response = client.post("/api/portfolio_copy", json={"profile": "fixed", "code_prefix": "X-"})
        assert response.status_code == 422
        assert "does not take a course code prefix" in response.json()["detail"]
        assert registry.list_jobs() == []

    @pytest.mark.parametrize("bad", ["", "FA 27-", "FA/27", "A" * 21])
    def test_invalid_prefix_returns_422(self, client, bad):
        """Empty, spaced, slashed and over-long prefixes are rejected."""
        response = client.post("/api/portfolio_copy", json={"profile": "faculty_awards", "code_prefix": bad})
        assert response.status_code == 422


class TestOverwrite:
    """The optional overwrite flag (Tenure & Promotion only)."""

    def _seen(self, client, monkeypatch, registry, body):
        """Start a run with the orchestrator stubbed and return what it received."""
        seen = {}
        _stub_run(monkeypatch, seen=seen)
        response = client.post("/api/portfolio_copy", json=body)
        assert response.status_code == 202
        wait_for_job(registry, response.json()["job_id"])
        return seen

    def test_profiles_expose_overwrite_support(self, client):
        """Only Tenure & Promotion offers overwrite (drives the form's checkbox)."""
        profiles = {p["key"]: p for p in client.get("/api/portfolio_copy/profiles").json()}
        assert profiles["tenure_promotion"]["supports_overwrite"] is True
        assert profiles["faculty_awards"]["supports_overwrite"] is False

    def test_overwrite_defaults_to_false(self, client, monkeypatch, registry):
        """Leaving overwrite out runs without it."""
        seen = self._seen(client, monkeypatch, registry, {"profile": "tenure_promotion", "emails": ["a@x.edu"]})
        assert seen["overwrite"] is False

    def test_overwrite_is_passed_to_the_run(self, client, monkeypatch, registry):
        """overwrite: true reaches the run."""
        seen = self._seen(client, monkeypatch, registry, {
            "profile": "tenure_promotion", "emails": ["a@x.edu"], "overwrite": True,
        })
        assert seen["overwrite"] is True

    def test_overwrite_on_faculty_awards_returns_422(self, client, registry):
        """Faculty Awards doesn't support overwrite, so the request is rejected and no job starts."""
        response = client.post("/api/portfolio_copy", json={"profile": "faculty_awards", "overwrite": True})
        assert response.status_code == 422
        assert "does not support overwrite" in response.json()["detail"]
        assert registry.list_jobs() == []


class TestNoEnvironmentChoice:
    """Runs always use live Canvas: there is no /environments endpoint."""

    def test_environments_endpoint_is_gone(self, client):
        """GET /environments is not a route (it falls through to the job lookup: unknown job)."""
        assert client.get("/api/portfolio_copy/environments").status_code == 404


class TestEndToEndSafety:
    """The real orchestration behind the route, with Canvas faked."""

    def test_dry_run_through_the_api_makes_no_canvas_writes(self, registry):
        """A default (dry-run) request through the full stack sends only GETs to Canvas."""
        methods: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the method and return one portfolio per sub-account listing."""
            methods.append(request.method)
            return httpx.Response(200, json=[{"id": 1, "name": "A", "course_code": "P-A"}])

        canvas = CanvasClient(base_url="https://canvas.test", token="t",  # noqa: S106
                              http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        app.dependency_overrides[get_job_registry] = lambda: registry
        app.dependency_overrides[get_canvas] = lambda: canvas
        with TestClient(app) as c:
            job_id = c.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
            wait_for_job(registry, job_id)
            rows = c.get(f"/api/portfolio_copy/{job_id}/rows").json()
        assert methods and set(methods) == {"GET"}
        assert len(rows) == 4 and all(r["dest_id"] is None for r in rows)

    def test_overwrite_dry_run_through_the_api_makes_no_canvas_writes(self, registry):
        """A dry run with overwrite on lists the destination and reports matches, but only sends GETs."""
        methods: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Answer the email search and the destination listing."""
            methods.append(request.method)
            if "search_term" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "name": "A", "course_code": "P-A"}])
            return httpx.Response(200, json=[{"id": 7, "name": "A R", "course_code": "P-A-R", "account_id": 368}])

        canvas = CanvasClient(base_url="https://canvas.test", token="t",  # noqa: S106
                              http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        app.dependency_overrides[get_job_registry] = lambda: registry
        app.dependency_overrides[get_canvas] = lambda: canvas
        with TestClient(app) as c:
            job_id = c.post("/api/portfolio_copy", json={
                "profile": "tenure_promotion", "emails": ["a@x.edu"], "overwrite": True,
            }).json()["job_id"]
            wait_for_job(registry, job_id)
            rows = c.get(f"/api/portfolio_copy/{job_id}/rows").json()
            summary = c.get(f"/api/portfolio_copy/{job_id}").json()["result"]["summary"]
        assert methods and set(methods) == {"GET"}
        assert rows[0]["deleted_ids"] == [7]
        assert summary["overwrite"] is True and summary["old_courses_deleted"] == 1


class TestCancel:
    """DELETE /{job_id}."""

    def test_cancel_unknown_job_returns_404(self, client):
        """Cancelling a job id that doesn't exist is a 404."""
        response = client.delete("/api/portfolio_copy/no-such-id")
        assert response.status_code == 404

    def test_cancel_running_job_stops_it(self, client, monkeypatch, registry):
        """Cancelling a running job returns 200 and the job ends as cancelled."""
        _stub_hanging_run(monkeypatch)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        _wait_running(registry, job_id)
        response = client.delete(f"/api/portfolio_copy/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert client.get(f"/api/portfolio_copy/{job_id}").json()["status"] == "cancelled"

    def test_cancel_finished_job_returns_409(self, client, monkeypatch, registry):
        """A job that already finished can't be cancelled."""
        _stub_run(monkeypatch)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.delete(f"/api/portfolio_copy/{job_id}")
        assert response.status_code == 409
        assert "succeeded" in response.json()["detail"]


class TestStatusAndStream:
    """GET /{job_id} and GET /{job_id}/stream."""

    def test_unknown_job_snapshot_returns_404(self, client):
        """Polling an unknown job id is a 404."""
        assert client.get("/api/portfolio_copy/no-such-id").status_code == 404

    def test_unknown_job_stream_returns_404(self, client):
        """Streaming an unknown job id is a 404."""
        assert client.get("/api/portfolio_copy/no-such-id/stream").status_code == 404

    def test_stream_sends_sse_frames_ending_with_result(self, client, monkeypatch, registry):
        """The stream is text/event-stream with one `data:` JSON frame per event, ending in a result carrying the summary."""
        _stub_run(monkeypatch)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/portfolio_copy/{job_id}/stream")
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [json.loads(line[len("data: "):]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert frames[-1]["type"] == "result"
        assert frames[-1]["data"]["result"]["summary"]["profile"] == "faculty_awards"


class TestRowsAndDownload:
    """GET /{job_id}/rows and GET /{job_id}/download."""

    _ROW = {"source_id": 101, "source_code": "P-SMITH-PORT", "dest_id": 999,
            "success": True, "error": None, "email": "jsmith@x.edu", "username": "jsmith",
            "deleted_ids": [501, 502]}

    def test_rows_and_download_after_completion(self, client, monkeypatch, registry):
        """After success, /rows returns the rows and /download returns an xlsx."""
        _stub_run(monkeypatch, rows=[self._ROW])
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)

        rows_resp = client.get(f"/api/portfolio_copy/{job_id}/rows")
        assert rows_resp.status_code == 200
        assert rows_resp.json()[0]["dest_id"] == 999

        download_resp = client.get(f"/api/portfolio_copy/{job_id}/download")
        assert download_resp.status_code == 200
        assert download_resp.headers["content-type"].startswith("application/vnd.openxmlformats")

    def test_download_xlsx_contents(self, client, monkeypatch, registry):
        """The xlsx has one 'Portfolio Copy' sheet with the expected headers and row values, and a job-based filename."""
        failed = {**self._ROW, "source_id": 102, "source_code": "P-ÁLVAREZ", "dest_id": None,
                  "success": False, "error": "Canvas API error 403"}
        _stub_run(monkeypatch, rows=[self._ROW, failed])
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/portfolio_copy/{job_id}/download")
        assert response.headers["content-disposition"] == f'attachment; filename="portfolio_copy_{job_id[:8]}.xlsx"'
        wb = load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Portfolio Copy"]
        values = list(wb["Portfolio Copy"].iter_rows(values_only=True))
        assert values[0] == ("email", "username", "source_id", "source_code", "dest_id", "success", "error", "deleted_ids")
        assert values[1] == ("jsmith@x.edu", "jsmith", 101, "P-SMITH-PORT", 999, True, None, "501, 502")
        assert values[2][3] == "P-ÁLVAREZ"
        assert values[2][5] is False and values[2][6] == "Canvas API error 403"

    def test_download_with_no_rows_has_headers_only(self, client, monkeypatch, registry):
        """A run that processed nothing still downloads a valid xlsx with just the header row."""
        _stub_run(monkeypatch)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        wait_for_job(registry, job_id)
        wb = load_workbook(io.BytesIO(client.get(f"/api/portfolio_copy/{job_id}/download").content))
        values = list(wb["Portfolio Copy"].iter_rows(values_only=True))
        assert len(values) == 1 and values[0][0] == "email"
        assert client.get(f"/api/portfolio_copy/{job_id}/rows").json() == []

    def test_rows_incomplete_returns_404_for_unknown_job(self, client):
        """/rows for an unknown job is a 404."""
        response = client.get("/api/portfolio_copy/no-such-id/rows")
        assert response.status_code == 404

    def test_download_unknown_job_returns_404(self, client):
        """/download for an unknown job is a 404."""
        assert client.get("/api/portfolio_copy/no-such-id/download").status_code == 404

    def test_rows_and_download_while_running_return_409(self, client, monkeypatch, registry):
        """A job that is still running has no rows or report yet: both return 409."""
        _stub_hanging_run(monkeypatch)
        job_id = client.post("/api/portfolio_copy", json={"profile": "faculty_awards"}).json()["job_id"]
        _wait_running(registry, job_id)
        assert client.get(f"/api/portfolio_copy/{job_id}/rows").status_code == 409
        assert client.get(f"/api/portfolio_copy/{job_id}/download").status_code == 409
        client.delete(f"/api/portfolio_copy/{job_id}")
        wait_for_job(registry, job_id)
