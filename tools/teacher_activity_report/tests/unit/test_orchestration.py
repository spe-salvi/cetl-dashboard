"""Unit tests for the teacher_activity_report orchestration function."""

from __future__ import annotations

import asyncio
import threading

import pytest

from elearning_shared.jobs import JobRegistry, JobStatus
from elearning_shared import web_login
from tools.teacher_activity_report.orchestration import run_teacher_activity_report

BASE_URL = "https://canvas.test"


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Give every test a configured live Canvas and a fake automatic login."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", "tok")
    monkeypatch.setenv("CANVAS_BACKDOOR_URL", "https://canvas.test/login/canvas")
    monkeypatch.setenv("CANVAS_ADMIN_USERNAME", "u")
    monkeypatch.setenv("CANVAS_ADMIN_PASSWORD", "p")
    monkeypatch.delenv("TAR_SEARCH_TERM", raising=False)
    monkeypatch.delenv("TAR_MAX_WORKERS", raising=False)
    monkeypatch.delenv("TAR_COMMENT_WORKERS", raising=False)
    # Stand in for the Playwright login.
    monkeypatch.setattr(web_login, "acquire_web_session", lambda base: ("sess", "csrf", "HeadlessChrome/1"))


def _stub_run_report(monkeypatch, rows=None, raise_exc=None, seen=None, warnings=()):
    """Replace the blocking pipeline with a fake that records its kwargs, sends one progress message and any warnings."""
    def fake(*, client, base_url, cookies, user_agent, term_id, search_term, max_workers,
             comment_workers, progress, warn, stop):
        """Fake run_report: record what orchestration passed in and return canned rows."""
        if seen is not None:
            seen.update(
                client=client, base_url=base_url, cookies=cookies, user_agent=user_agent,
                term_id=term_id, search_term=search_term, max_workers=max_workers,
                comment_workers=comment_workers, stop=stop,
            )
        progress("stubbed phase message")
        for message in warnings:
            warn(message)
        if raise_exc:
            raise raise_exc
        return rows or []

    monkeypatch.setattr("tools.teacher_activity_report.orchestration.run_report", fake)


def _submit(request_data):
    """Submit one orchestration run to a fresh registry and return the job."""
    registry = JobRegistry()
    return registry.submit(
        tool="teacher_activity_report",
        work=lambda j: run_teacher_activity_report(j, request_data),
    )


class TestRunTeacherActivityReport:
    async def test_missing_term_id_raises(self):
        """A request without a term id fails the job with a message naming term_id."""
        job = _submit({})
        await job._task
        assert job.error is not None
        assert "term_id" in job.error

    async def test_missing_login_credentials_raises(self, monkeypatch):
        """Without the backdoor login settings the job fails and says which env vars to set."""
        monkeypatch.delenv("CANVAS_BACKDOOR_URL", raising=False)
        job = _submit({"term_id": 1})
        await job._task
        assert job.error is not None
        assert "CANVAS_ADMIN_TOTP_SECRET" in job.error

    async def test_login_failure_raises_clear_error(self, monkeypatch):
        """An exception from the automatic login becomes a readable 'Automatic Canvas login failed' error."""
        def boom(base):
            """Fake login that always fails."""
            raise RuntimeError("playwright unavailable")
        monkeypatch.setattr(web_login, "acquire_web_session", boom)
        job = _submit({"term_id": 1})
        await job._task
        assert "Automatic Canvas login failed: playwright unavailable" in job.error

    async def test_login_session_and_user_agent_reach_the_scraper(self, monkeypatch):
        """The login's session cookie, CSRF token and browser User-Agent are handed to the pipeline."""
        seen = {}
        _stub_run_report(monkeypatch, rows=[], seen=seen)
        job = _submit({"term_id": 1})
        await job._task
        assert seen["cookies"] == {"canvas_session": "sess", "_csrf_token": "csrf"}
        assert seen["user_agent"] == "HeadlessChrome/1"

    async def test_defaults_come_from_tool_settings(self, monkeypatch):
        """With no overrides in the request, search term and worker counts use the TAR_* defaults."""
        seen = {}
        _stub_run_report(monkeypatch, rows=[], seen=seen)
        job = _submit({"term_id": 7})
        await job._task
        assert seen["term_id"] == 7
        assert seen["search_term"] == "-OL-"
        assert seen["max_workers"] == 20
        assert seen["comment_workers"] == 5
        assert seen["base_url"] == BASE_URL

    async def test_request_search_term_wins_and_worker_counts_come_from_settings(self, monkeypatch):
        """The request's search term overrides the env default; worker counts always come from the env."""
        monkeypatch.setenv("TAR_SEARCH_TERM", "-ENV-")
        monkeypatch.setenv("TAR_MAX_WORKERS", "3")
        monkeypatch.setenv("TAR_COMMENT_WORKERS", "2")
        seen = {}
        _stub_run_report(monkeypatch, rows=[], seen=seen)
        job = _submit({"term_id": 7, "search_term": "-ONLINE-", "max_workers": 9, "comment_workers": 9})
        await job._task
        assert seen["search_term"] == "-ONLINE-"
        assert seen["max_workers"] == 3
        assert seen["comment_workers"] == 2

    async def test_successful_run_returns_rows_and_stats(self, monkeypatch):
        """A finished run returns the rows plus row/course/teacher counts."""
        rows = [
            {"SIS Course ID": "THE-101-OL-A", "Course Name": "Intro", "Teacher Name": "Smith, J",
             "Student Name": "Doe, Jane", "Current Score": "92"},
        ]
        _stub_run_report(monkeypatch, rows=rows)

        job = _submit({"term_id": 1})
        await job._task

        assert job.result["rows"] == rows
        assert job.result["stats"]["row_count"] == 1
        assert job.result["stats"]["course_count"] == 1
        assert job.result["stats"]["teacher_count"] == 1
        assert job.result["stats"]["warning_count"] == 0
        assert "env" not in job.result["stats"]

    async def test_course_and_teacher_counts_are_distinct(self, monkeypatch):
        """Several students in the same course/teacher count once; a second teacher counts separately."""
        rows = [
            {"SIS Course ID": "A", "Teacher Name": "T1", "Student Name": "S1"},
            {"SIS Course ID": "A", "Teacher Name": "T1", "Student Name": "S2"},
            {"SIS Course ID": "A", "Teacher Name": "T2", "Student Name": "S1"},
        ]
        _stub_run_report(monkeypatch, rows=rows)
        job = _submit({"term_id": 1})
        await job._task
        stats = job.result["stats"]
        assert (stats["row_count"], stats["course_count"], stats["teacher_count"]) == (3, 1, 2)

    async def test_stray_env_still_runs_against_live(self, monkeypatch):
        """An old request's env='beta' is ignored: the run uses live CANVAS_BASE_URL."""
        seen = {}
        _stub_run_report(monkeypatch, rows=[], seen=seen)
        job = _submit({"term_id": 1, "env": "beta"})
        await job._task
        assert job.error is None
        assert seen["base_url"] == BASE_URL

    async def test_pipeline_exception_fails_the_job(self, monkeypatch):
        """An error raised by the pipeline (e.g. an expired-session ScrapingError) marks the job FAILED with its message."""
        _stub_run_report(monkeypatch, raise_exc=RuntimeError("Canvas returned a login page"))
        job = _submit({"term_id": 1})
        await job._task
        assert job.status == JobStatus.FAILED
        assert "login page" in job.error

    async def test_no_rows_emits_warning(self, monkeypatch):
        """An empty report emits a warning telling the user to check the term and search term."""
        _stub_run_report(monkeypatch, rows=[])
        job = _submit({"term_id": 1})
        events = [e async for e in job.stream()]
        assert any(e.type == "warning" for e in events)

    async def test_progress_callback_reaches_job_events(self, monkeypatch):
        """A progress message sent from the worker thread arrives on the job's event stream."""
        _stub_run_report(monkeypatch, rows=[])
        job = _submit({"term_id": 1})
        events = [e async for e in job.stream()]
        progress_events = [e for e in events if e.type == "progress"]
        assert any("stubbed phase message" in (e.data.get("message") or "") for e in progress_events)

    async def test_pipeline_warnings_become_events_and_are_counted(self, monkeypatch):
        """Each skipped item the pipeline reports arrives as a warning event and is counted in stats."""
        _stub_run_report(
            monkeypatch, rows=[{"SIS Course ID": "A", "Teacher Name": "T"}],
            warnings=["Skipped course 5: 403", "Skipped course 6 / teacher 9: timeout"],
        )
        job = _submit({"term_id": 1})
        events = [e async for e in job.stream()]
        warning_messages = [e.data["message"] for e in events if e.type == "warning"]
        assert warning_messages == ["Skipped course 5: 403", "Skipped course 6 / teacher 9: timeout"]
        assert job.result["stats"]["warning_count"] == 2

    async def test_cancel_sets_the_pipeline_stop_event(self, monkeypatch):
        """Cancelling the job signals the worker thread to stop instead of letting it scrape on."""
        started = threading.Event()
        seen = {}

        def blocking(*, stop, progress, **_):
            """Fake pipeline that runs until told to stop."""
            seen["stop"] = stop
            started.set()
            stop.wait(5)
            return []

        monkeypatch.setattr("tools.teacher_activity_report.orchestration.run_report", blocking)
        job = _submit({"term_id": 1})
        assert await asyncio.to_thread(started.wait, 5)
        assert not seen["stop"].is_set()

        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job._task
        assert job.status == JobStatus.CANCELLED
        assert seen["stop"].is_set()
