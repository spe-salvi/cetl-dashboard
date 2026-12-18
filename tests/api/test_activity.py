"""Tests for the activity log (api.activity) and its routes (/api/activity)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from api.activity import (
    ActivityLog,
    ActivityMiddleware,
    describe,
    record_job,
    request_detail,
    should_log,
)
from api.main import app as real_app
from api.routes.activity import router as activity_router
from elearning_shared.jobs import JobRegistry

USER = {"X-Remote-User": "EXAMPLE\\jdoe"}
JOB_ID = "0b5e8f9c-1d2e-4f3a-8b7c-6d5e4f3a2b1c"


# ---------------------------------------------------------------------------
# What gets logged, and how it's described
# ---------------------------------------------------------------------------

class TestShouldLog:
    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
    def test_changes_are_logged(self, method):
        assert should_log(method, "/api/publish_courses")

    @pytest.mark.parametrize("path", [
        "/api/gradebook_export/abc/download",
        "/api/ms_lti_report/abc/segments/x/download",
    ])
    def test_downloads_are_logged(self, path):
        assert should_log("GET", path)

    @pytest.mark.parametrize("path", [
        "/api/canvas_tab_auditor/abc",
        "/api/canvas_tab_auditor/abc/stream",
        "/api/terms",
        "/api/activity",
    ])
    def test_other_gets_are_not(self, path):
        """Polls, progress streams and form data are the page checking on things by itself."""
        assert not should_log("GET", path)

    def test_outside_api_is_not(self):
        assert not should_log("POST", "/health")


class TestDescribe:
    def test_request_that_started_a_job(self):
        assert describe("POST", "/api/publish_courses", ["j1"]) == (
            "publish_courses", "Started a run", "j1")

    def test_cancel(self):
        assert describe("DELETE", f"/api/delete_inactive/{JOB_ID}", []) == (
            "delete_inactive", "Cancelled a run", JOB_ID)

    def test_download(self):
        assert describe("GET", f"/api/gradebook_export/{JOB_ID}/download", []) == (
            "gradebook_export", "Downloaded results", JOB_ID)

    def test_anything_else_shows_method_and_path_with_job_ids_hidden(self):
        assert describe("POST", f"/api/portfolio_copy/{JOB_ID}/reconcile", []) == (
            "portfolio_copy", "POST /{job}/reconcile", JOB_ID)
        assert describe("DELETE", "/api/lpi_management/files/history/a.xlsx", []) == (
            "lpi_management", "DELETE /files/history/a.xlsx", None)


class TestRequestDetail:
    def test_json_body(self):
        assert json.loads(request_detail("application/json", b'{"term_id": 5}', b"")) == {"term_id": 5}

    def test_secrets_are_blanked_at_any_depth(self):
        body = json.dumps({
            "archive_password": "hunter2",
            "nested": {"api_token": "t", "ok": 1},
            "list": [{"client_secret": "s"}],
        }).encode()
        detail = json.loads(request_detail("application/json", body, b""))
        assert detail == {
            "archive_password": "***",
            "nested": {"api_token": "***", "ok": 1},
            "list": [{"client_secret": "***"}],
        }

    def test_query_string_when_no_json_body(self):
        assert json.loads(request_detail("", b"", b"dry_run=true&id=1&id=2")) == {
            "dry_run": "true", "id": ["1", "2"]}

    def test_uploads_and_empty_requests_have_no_detail(self):
        assert request_detail("multipart/form-data; boundary=x", b"--x...", b"") is None
        assert request_detail("", b"", b"") is None

    def test_long_parameters_are_cut(self):
        body = json.dumps({"course_ids": list(range(5000))}).encode()
        detail = request_detail("application/json", body, b"")
        assert len(detail) == 4000 and detail.endswith("…")


# ---------------------------------------------------------------------------
# ActivityLog storage
# ---------------------------------------------------------------------------

@pytest.fixture
async def log(tmp_path):
    activity = ActivityLog(tmp_path / "activity.db")
    yield activity
    await activity.close()


async def _add(log, **overrides):
    entry = {"kind": "request", "action": "Started a run", "outcome": "ok",
             "user": "EXAMPLE\\jdoe", "tool": "publish_courses"}
    entry.update(overrides)
    await log.record(**entry)


class TestActivityLog:
    async def test_newest_first_with_total(self, log):
        await _add(log, action="first")
        await _add(log, action="second")
        rows, total = await log.query()
        assert total == 2
        assert [r["action"] for r in rows] == ["second", "first"]

    async def test_user_filter_ignores_case(self, log):
        await _add(log)
        await _add(log, user="EXAMPLE\\other")
        rows, total = await log.query(user="example\\JDOE")
        assert total == 1 and rows[0]["user"] == "EXAMPLE\\jdoe"

    async def test_tool_and_outcome_filters(self, log):
        await _add(log)
        await _add(log, tool="delete_inactive", outcome="failed")
        assert (await log.query(tool="delete_inactive"))[1] == 1
        assert (await log.query(outcome="failed"))[1] == 1
        assert (await log.query(tool="publish_courses", outcome="failed"))[1] == 0

    async def test_time_range(self, log):
        now = datetime.now(timezone.utc)
        await _add(log, action="old", at=now - timedelta(days=3))
        await _add(log, action="new", at=now)
        since = (now - timedelta(days=1)).isoformat()
        rows, _ = await log.query(since=since)
        assert [r["action"] for r in rows] == ["new"]
        rows, _ = await log.query(until=since)
        assert [r["action"] for r in rows] == ["old"]

    async def test_search_matches_parameters(self, log):
        await _add(log, detail='{"term_id":122}')
        await _add(log)
        rows, total = await log.query(search="122")
        assert total == 1 and rows[0]["detail"] == '{"term_id":122}'

    async def test_paging(self, log):
        for i in range(5):
            await _add(log, action=str(i))
        rows, total = await log.query(limit=2, offset=2)
        assert total == 5
        assert [r["action"] for r in rows] == ["2", "1"]

    async def test_filters_lists_users_and_tools(self, log):
        await _add(log)
        await _add(log, user="EXAMPLE\\abe", tool="cache")
        await _add(log, user=None, kind="job")
        assert await log.filters() == {
            "users": ["EXAMPLE\\abe", "EXAMPLE\\jdoe"],
            "tools": ["cache", "publish_courses"],
        }

    async def test_entries_past_retention_are_removed_on_open(self, tmp_path):
        path = tmp_path / "activity.db"
        first = ActivityLog(path)
        await _add(first, action="ancient", at=datetime.now(timezone.utc) - timedelta(days=400))
        await _add(first, action="recent")
        await first.close()

        reopened = ActivityLog(path)
        try:
            rows, _ = await reopened.query()
            assert [r["action"] for r in rows] == ["recent"]
        finally:
            await reopened.close()

    async def test_record_after_close_is_dropped_quietly(self, log):
        await log.close()
        await _add(log)  # must not raise

    async def test_write_failure_never_raises(self, tmp_path):
        broken = ActivityLog(tmp_path / "missing_folder" / "activity.db")
        await _add(broken)  # folder doesn't exist: logged, not raised
        await broken.close()


# ---------------------------------------------------------------------------
# Middleware + job hook, on a small app shaped like a tool
# ---------------------------------------------------------------------------

def _make_app(db_path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.activity = ActivityLog(db_path)
        app.state.jobs = JobRegistry(on_finish=lambda job: record_job(app.state.activity, job))
        yield
        await app.state.activity.close()

    demo = FastAPI(lifespan=lifespan)

    @demo.post("/api/demo")
    async def start(body: dict):
        async def work(job):
            if body.get("fail"):
                raise RuntimeError("Canvas said no")
            return {"done": True}

        job = demo.state.jobs.submit(tool="demo", work=work)
        return {"job_id": job.id, "user": job.user}

    @demo.post("/api/demo/slow")
    async def start_slow():
        async def work(job):
            await asyncio.sleep(10)

        job = demo.state.jobs.submit(tool="demo", work=work)
        return {"job_id": job.id}

    @demo.delete("/api/demo/{job_id}")
    async def cancel(job_id: str):
        demo.state.jobs.get(job_id).cancel()
        return {"ok": True}

    @demo.get("/api/demo/{job_id}")
    async def status(job_id: str):
        return demo.state.jobs.get(job_id).snapshot()

    @demo.get("/api/demo/{job_id}/download")
    async def download(job_id: str):
        return PlainTextResponse("a,b\n")

    @demo.post("/api/demo/refuse")
    async def refuse():
        raise HTTPException(400, "nope")

    @demo.post("/api/demo/crash")
    async def crash():
        raise RuntimeError("bug")

    demo.include_router(activity_router)
    demo.add_middleware(ActivityMiddleware)
    return demo


def _entries(client, expected: int, timeout: float = 2.0) -> list[dict]:
    """Poll /api/activity until it holds ``expected`` entries (jobs finish in the background)."""
    deadline = time.monotonic() + timeout
    while True:
        data = client.get("/api/activity").json()
        if data["total"] >= expected or time.monotonic() > deadline:
            return list(reversed(data["rows"]))  # oldest first
        time.sleep(0.02)


class TestMiddleware:
    def test_started_run_and_its_outcome_are_logged_with_the_user(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db")) as client:
            started = client.post("/api/demo", json={"term_id": 7}, headers=USER).json()
            assert started["user"] == "EXAMPLE\\jdoe"  # the job knows who started it

            request, finished = _entries(client, 2)

        assert request["kind"] == "request"
        assert request["user"] == "EXAMPLE\\jdoe"
        assert request["tool"] == "demo"
        assert request["action"] == "Started a run"
        assert request["job_id"] == started["job_id"]
        assert request["outcome"] == "ok" and request["status"] == 200
        assert json.loads(request["detail"]) == {"term_id": 7}

        assert finished["kind"] == "job"
        assert finished["user"] == "EXAMPLE\\jdoe"
        assert finished["job_id"] == started["job_id"]
        assert finished["action"] == "Run finished"
        assert finished["outcome"] == "ok"

    def test_failed_run_records_the_error(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db")) as client:
            client.post("/api/demo", json={"fail": True}, headers=USER)
            _, finished = _entries(client, 2)
        assert finished["action"] == "Run failed"
        assert finished["outcome"] == "failed"
        assert finished["detail"] == "Canvas said no"

    def test_cancel_is_logged_and_the_run_ends_cancelled(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db")) as client:
            job_id = client.post("/api/demo/slow", headers=USER).json()["job_id"]
            client.delete(f"/api/demo/{job_id}", headers=USER)
            entries = _entries(client, 3)
        actions = {e["action"]: e for e in entries}
        assert actions["Cancelled a run"]["job_id"] == job_id
        assert actions["Run cancelled"]["outcome"] == "cancelled"

    def test_status_polls_are_not_logged_but_downloads_are(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db")) as client:
            job_id = client.post("/api/demo", json={}, headers=USER).json()["job_id"]
            _entries(client, 2)
            client.get(f"/api/demo/{job_id}", headers=USER)
            client.get(f"/api/demo/{job_id}/download", headers=USER)
            entries = _entries(client, 3)
        assert len(entries) == 3
        assert entries[-1]["action"] == "Downloaded results"
        assert entries[-1]["job_id"] == job_id

    def test_refused_and_crashed_requests_are_failures(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db"), raise_server_exceptions=False) as client:
            assert client.post("/api/demo/refuse", headers=USER).status_code == 400
            assert client.post("/api/demo/crash", headers=USER).status_code == 500
            refused, crashed = _entries(client, 2)
        assert (refused["status"], refused["outcome"]) == (400, "failed")
        assert (crashed["status"], crashed["outcome"]) == (500, "failed")

    def test_no_user_header_logs_no_user(self, tmp_path):
        with TestClient(_make_app(tmp_path / "a.db")) as client:
            client.post("/api/demo/refuse")
            (entry,) = _entries(client, 1)
        assert entry["user"] is None


# ---------------------------------------------------------------------------
# /api/activity on the real app
# ---------------------------------------------------------------------------

class TestRoutes:
    def test_real_app_logs_and_lists(self):
        with TestClient(real_app) as client:
            client.post("/api/cache/invalidate/courses", headers=USER)
            data = client.get("/api/activity", params={"user": "example\\jdoe"}).json()
            filters = client.get("/api/activity/filters").json()
        assert data["total"] == 1
        assert data["rows"][0]["tool"] == "cache"
        assert filters == {"users": ["EXAMPLE\\jdoe"], "tools": ["cache"]}

    def test_reading_the_log_is_not_logged(self):
        with TestClient(real_app) as client:
            client.get("/api/activity")
            client.get("/api/activity/filters")
            assert client.get("/api/activity").json()["total"] == 0

    def test_export_is_csv_with_the_same_filters(self):
        with TestClient(real_app) as client:
            client.post("/api/cache/invalidate/courses", headers=USER)
            client.post("/api/cache/invalidate/users")
            response = client.get("/api/activity/export", params={"user": "EXAMPLE\\jdoe"})
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == 1
        assert rows[0]["path"] == "/api/cache/invalidate/courses"

    @pytest.mark.parametrize("params", [
        {"outcome": "maybe"},
        {"since": "last tuesday"},
        {"limit": 0},
        {"limit": 501},
    ])
    def test_bad_filters_are_rejected(self, params):
        with TestClient(real_app) as client:
            assert client.get("/api/activity", params=params).status_code == 422
