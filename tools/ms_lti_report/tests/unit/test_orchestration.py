"""Unit tests for the ms_lti_report orchestration function."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.ms_lti_report.orchestration import run_ms_lti_report


def _course(course_id, sis_id):
    """Build a minimal Canvas course dict as returned by the account courses listing."""
    return {"id": course_id, "sis_course_id": sis_id}


def _mock_canvas(courses=None, tab_rows_by_course=None):
    """
    tab_rows_by_course: {course_id: [tab dict, ...]} — modules/assignments
    default to empty so only tabs drive detected rows in these tests.
    """
    canvas = AsyncMock()

    async def get_paginated_json(path, params=None):
        """Answer the course listing and each course's tabs; modules/assignments are empty."""
        if path.endswith("/courses"):
            return courses or []
        if path.endswith("/tabs"):
            course_id = int(path.split("/")[4])
            return (tab_rows_by_course or {}).get(course_id, [])
        if path.endswith("/modules"):
            return []
        if path.endswith("/assignments"):
            return []
        raise AssertionError(f"unexpected path: {path}")

    canvas.get_paginated_json.side_effect = get_paginated_json
    canvas._cache = None
    canvas.http_client = object()
    return canvas


def _make_flaky(canvas, failing_path, exc):
    """Wrap a mock canvas so one exact path raises ``exc`` and the rest behave normally."""
    real_side_effect = canvas.get_paginated_json.side_effect

    async def flaky(path, params=None):
        """Raise for the chosen path, otherwise delegate to the original fake."""
        if path == failing_path:
            raise exc
        return await real_side_effect(path, params)

    canvas.get_paginated_json.side_effect = flaky


async def _run(request_data, canvas):
    """Submit a scan job, drain its event stream, and return (job, events)."""
    registry = JobRegistry()
    job = registry.submit(
        tool="ms_lti_report",
        work=lambda j: run_ms_lti_report(j, request_data, canvas=canvas),
    )
    events = [e async for e in job.stream()]
    return job, events


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Give the shared settings a default account and live credentials for every test."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN", "tok")


class TestRunMsLtiReport:
    async def test_missing_term_id_raises(self):
        """A request with no term_id fails the job with a message naming term_id."""
        registry = JobRegistry()
        canvas = _mock_canvas()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {}, canvas=canvas),
        )
        await job._task
        assert job.error is not None
        assert "term_id" in job.error

    async def test_successful_run_returns_rows_and_stats(self):
        """A course with a OneNote tab yields one row and matching stats."""
        canvas = _mock_canvas(
            courses=[_course(1, "THE-101-OL-A")],
            tab_rows_by_course={1: [{"visibility": "public", "label": "OneNote"}]},
        )
        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        await job._task

        assert job.result["stats"]["courses_found"] == 1
        assert job.result["stats"]["types_found"] == 1
        assert job.result["rows"][0]["type_name"] == "OneNote Tab"

    async def test_result_shape(self):
        """The result holds rows, the full stats block, and a metrics snapshot."""
        canvas = _mock_canvas(courses=[_course(1, "A-1")])
        job, _ = await _run({"term_id": 101}, canvas)
        assert set(job.result) == {"rows", "stats", "metrics"}
        assert job.result["stats"] == {
            "env": "live", "term_id": 101, "courses_found": 1, "types_found": 0,
            "courses_with_matches": 0, "courses_failed": 0,
        }
        assert isinstance(job.result["metrics"], dict)

    async def test_multiple_courses_scanned_concurrently(self):
        """Every listed course is scanned and its matches counted."""
        canvas = _mock_canvas(
            courses=[_course(1, "A-1"), _course(2, "A-2")],
            tab_rows_by_course={
                1: [{"visibility": "public", "label": "OneNote"}],
                2: [{"visibility": "public", "label": "Office 365"}],
            },
        )
        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        await job._task
        assert job.result["stats"]["courses_found"] == 2
        assert job.result["stats"]["types_found"] == 2
        assert job.result["stats"]["courses_with_matches"] == 2

    async def test_courses_without_sis_id_counted_separately(self):
        """Regression: two matching courses lacking SIS IDs count as two courses with matches, not one."""
        canvas = _mock_canvas(
            courses=[_course(1, None), _course(2, None)],
            tab_rows_by_course={
                1: [{"visibility": "public", "label": "OneNote"}],
                2: [{"visibility": "public", "label": "OneNote"}],
            },
        )
        job, _ = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["courses_with_matches"] == 2

    async def test_one_course_failure_does_not_abort_batch(self):
        """A crash scanning one course leaves the job succeeded with the other course's rows."""
        canvas = _mock_canvas(
            courses=[_course(1, "A-1"), _course(2, "A-2")],
            tab_rows_by_course={2: [{"visibility": "public", "label": "OneNote"}]},
        )
        _make_flaky(canvas, "/api/v1/courses/1/tabs", RuntimeError("Canvas 500"))

        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        await job._task

        assert job.error is None
        assert job.result["stats"]["types_found"] == 1

    async def test_course_failure_reported_as_warning_and_stat(self):
        """A Canvas 403 on one course emits a warning naming it and bumps courses_failed."""
        canvas = _mock_canvas(
            courses=[_course(1, "A-1"), _course(2, "A-2")],
            tab_rows_by_course={2: [{"visibility": "public", "label": "OneNote"}]},
        )
        _make_flaky(
            canvas, "/api/v1/courses/1/assignments",
            CanvasApiError("Forbidden", status_code=403),
        )
        job, events = await _run({"term_id": 101}, canvas)

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["courses_failed"] == 1
        warnings = [e.data["message"] for e in events if e.type == "warning"]
        assert any("A-1" in m and "Forbidden" in m for m in warnings)

    async def test_failed_course_still_counts_toward_progress(self):
        """Progress reaches total/total even when a course fails."""
        canvas = _mock_canvas(courses=[_course(1, "A-1")])
        _make_flaky(canvas, "/api/v1/courses/1/tabs", RuntimeError("boom"))
        _, events = await _run({"term_id": 101}, canvas)
        last = [e for e in events if e.type == "progress"][-1]
        assert (last.data["completed"], last.data["total"], last.data["pct"]) == (1, 1, 100)

    async def test_course_listing_failure_fails_job(self):
        """If the term's course list can't be fetched, the whole job fails with the Canvas error."""
        canvas = _mock_canvas()
        _make_flaky(canvas, "/api/v1/accounts/1/courses", CanvasApiError("Unauthorized", status_code=401))
        job, events = await _run({"term_id": 101}, canvas)
        assert job.status == JobStatus.FAILED
        assert "Unauthorized" in job.error
        assert events[-1].type == "error"

    async def test_no_matches_emits_warning(self):
        """A run with zero matches emits a warning event."""
        canvas = _mock_canvas(courses=[_course(1, "A-1")])
        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        assert any(e.type == "warning" for e in events)

    async def test_empty_term_succeeds_with_zero_counts(self):
        """A term with no courses completes with zero counts, no progress events, and a warning."""
        canvas = _mock_canvas(courses=[])
        job, events = await _run({"term_id": 101}, canvas)
        assert job.status == JobStatus.SUCCEEDED
        assert job.result["rows"] == []
        assert job.result["stats"]["courses_found"] == 0
        assert not any(e.type == "progress" for e in events)
        assert any(e.type == "warning" for e in events)

    async def test_progress_events_emitted(self):
        """Each scanned course emits a progress event with a completed count."""
        canvas = _mock_canvas(courses=[_course(1, "A-1")])
        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        progress = [e for e in events if e.type == "progress"]
        assert any(e.data.get("completed") == 1 for e in progress)

    async def test_event_order_start_progress_result(self):
        """The stream opens with start, emits one progress per course, and ends with result."""
        canvas = _mock_canvas(
            courses=[_course(1, "A-1"), _course(2, "A-2")],
            tab_rows_by_course={1: [{"visibility": "public", "label": "OneNote"}]},
        )
        _, events = await _run({"term_id": 101}, canvas)
        types = [e.type for e in events]
        assert types[0] == "start"
        assert types[-1] == "result"
        progress = [e for e in events if e.type == "progress"]
        assert [e.data["completed"] for e in progress] == [1, 2]
        assert progress[-1].data["desc"] == "Scanned 2/2 course(s)"

    async def test_default_account_and_term_filter_used(self):
        """Without account_id the shared CANVAS_ACCOUNT_ID is used, filtered by the term."""
        canvas = _mock_canvas()
        await _run({"term_id": 101}, canvas)
        first = canvas.get_paginated_json.await_args_list[0]
        assert first.args[0] == "/api/v1/accounts/1/courses"
        assert first.kwargs["params"] == {"enrollment_term_id": 101}

    async def test_explicit_account_id_overrides_default(self):
        """A request's account_id replaces the default account in the courses listing."""
        canvas = _mock_canvas()
        await _run({"term_id": 101, "account_id": 77}, canvas)
        assert canvas.get_paginated_json.await_args_list[0].args[0] == "/api/v1/accounts/77/courses"

    async def test_concurrency_limits_parallel_scans(self):
        """With concurrency=1, no two courses are scanned at the same time."""
        canvas = _mock_canvas(courses=[_course(i, f"C-{i}") for i in range(1, 5)])
        real = canvas.get_paginated_json.side_effect
        active = 0
        peak = 0

        async def tracking(path, params=None):
            """Track how many course tab fetches are in flight at once."""
            nonlocal active, peak
            if path.endswith("/tabs"):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.01)
                active -= 1
            return await real(path, params)

        canvas.get_paginated_json.side_effect = tracking
        await _run({"term_id": 101, "concurrency": 1}, canvas)
        assert peak == 1

    async def test_cancel_stops_job(self):
        """Cancelling mid-scan ends the job as CANCELLED with a cancelled event."""
        canvas = _mock_canvas(courses=[_course(1, "A-1")])
        real = canvas.get_paginated_json.side_effect
        started = asyncio.Event()

        async def slow(path, params=None):
            """Block the tabs call so the test can cancel while the scan is in progress."""
            if path.endswith("/tabs"):
                started.set()
                await asyncio.sleep(10)
            return await real(path, params)

        canvas.get_paginated_json.side_effect = slow
        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(j, {"term_id": 101}, canvas=canvas),
        )
        await started.wait()
        assert job.cancel()
        events = [e async for e in job.stream()]
        assert job.status == JobStatus.CANCELLED
        assert events[-1].type == "cancelled"

    async def test_beta_env_builds_separate_client(self, monkeypatch):
        """env=beta scans through a new beta client, never the injected live one."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-tok")

        beta_canvas = _mock_canvas(courses=[])
        monkeypatch.setattr(
            "tools.ms_lti_report.orchestration.CanvasClient",
            lambda **kwargs: beta_canvas,
        )

        live_canvas = _mock_canvas(courses=[_course(1, "A-1")])

        registry = JobRegistry()
        job = registry.submit(
            tool="ms_lti_report",
            work=lambda j: run_ms_lti_report(
                j, {"term_id": 101, "env": "beta"}, canvas=live_canvas,
            ),
        )
        await job._task
        assert job.result["stats"]["env"] == "beta"
        live_canvas.get_paginated_json.assert_not_awaited()
        beta_canvas.get_paginated_json.assert_awaited()

    async def test_beta_client_gets_beta_credentials_and_shared_pool(self, monkeypatch):
        """The beta client is built from the beta env vars and borrows the live client's pool and cache."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test/")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-tok")
        captured = {}

        def fake_client(**kwargs):
            """Record the constructor arguments and return an empty fake client."""
            captured.update(kwargs)
            return _mock_canvas(courses=[])

        monkeypatch.setattr("tools.ms_lti_report.orchestration.CanvasClient", fake_client)
        live = _mock_canvas()
        await _run({"term_id": 101, "env": "beta"}, live)
        assert captured == {
            "base_url": "https://beta.canvas.test",
            "token": "beta-tok",
            "cache": live._cache,
            "http_client": live.http_client,
        }

    async def test_beta_without_credentials_fails_job(self, monkeypatch):
        """env=beta with no beta env vars fails the job with a config error naming the variable."""
        monkeypatch.delenv("CANVAS_BASE_URL_BETA", raising=False)
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        job, _ = await _run({"term_id": 101, "env": "beta"}, _mock_canvas())
        assert job.status == JobStatus.FAILED
        assert "CANVAS_BASE_URL_BETA" in job.error
