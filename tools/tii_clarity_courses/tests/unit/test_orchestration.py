"""Unit tests for the tii_clarity_courses orchestration function."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.tii_clarity_courses.orchestration import run_tii_clarity_courses

WRITING_URL = "https://lti.int.turnitin.com/launch/athena"


def _course(course_id, sis_id):
    """Build a minimal Canvas course dict."""
    return {"id": course_id, "sis_course_id": sis_id}


def _assignment(aid, url):
    """Build an external-tool assignment launching the given URL."""
    return {
        "id": aid, "name": f"Assignment {aid}",
        "submission_types": ["external_tool"],
        "external_tool_tag_attributes": {"url": url},
    }


def _mock_canvas(courses_by_term: dict[int, list[dict]], assignments_by_course: dict[int, list[dict]]):
    """A fake CanvasClient answering course-list calls by term and assignment calls by course id."""
    canvas = AsyncMock()

    async def get_paginated_json(path, params=None):
        """Route a fake paginated GET to the term or course lookup tables."""
        if "courses" in path and "/assignments" not in path:
            term_id = (params or {}).get("enrollment_term_id")
            return courses_by_term.get(term_id, [])
        course_id = int(path.split("/")[4])
        return assignments_by_course.get(course_id, [])

    canvas.get_paginated_json.side_effect = get_paginated_json
    canvas._cache = None
    canvas.http_client = object()
    return canvas


def _submit(canvas, request_data):
    """Submit a scan to a fresh registry and return the job."""
    registry = JobRegistry()
    return registry.submit(
        tool="tii_clarity_courses",
        work=lambda j: run_tii_clarity_courses(j, request_data, canvas=canvas),
    )


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Give the shared settings a Canvas account, URL and token for every test."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN", "tok")


class TestRunTiiClarityCourses:
    async def test_successful_run_returns_rows_and_stats(self):
        """A one-term, one-course scan returns the Clarity row and matching stats."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(1, "THE-101-OL-A")]},
            assignments_by_course={1: [_assignment(50, WRITING_URL)]},
        )
        job = _submit(canvas, {"terms": [101], "env": "live"})
        await job._task

        assert job.result["stats"]["terms_scanned"] == 1
        assert job.result["stats"]["courses_found"] == 1
        assert job.result["stats"]["assignments_found"] == 1
        assert job.result["stats"]["courses_failed"] == []
        assert job.result["stats"]["terms_failed"] == []
        assert job.result["rows"][0]["clarity_type"] == "Writing Clarity"

    async def test_multiple_terms_accumulate_courses(self):
        """Courses from every requested term are scanned."""
        canvas = _mock_canvas(
            courses_by_term={
                101: [_course(1, "A-1")],
                102: [_course(2, "A-2"), _course(3, "A-3")],
            },
            assignments_by_course={},
        )
        job = _submit(canvas, {"terms": [101, 102]})
        await job._task
        assert job.result["stats"]["courses_found"] == 3
        assert job.result["stats"]["terms_scanned"] == 2

    async def test_no_terms_requested_uses_config_default(self, monkeypatch):
        """Without a term list the TII_TERMS setting is used."""
        monkeypatch.setenv("TII_TERMS", "555")
        canvas = _mock_canvas(courses_by_term={555: []}, assignments_by_course={})
        job = _submit(canvas, {})
        await job._task
        assert job.result["stats"]["terms"] == [555]

    async def test_duplicate_terms_scanned_once(self):
        """A term listed twice is only listed once, so its courses are not double-counted."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(1, "A-1")]},
            assignments_by_course={1: [_assignment(50, WRITING_URL)]},
        )
        job = _submit(canvas, {"terms": [101, 101]})
        await job._task
        assert job.result["stats"]["terms"] == [101]
        assert job.result["stats"]["courses_found"] == 1
        assert len(job.result["rows"]) == 1

    async def test_course_list_uses_request_account_and_per_page(self):
        """Courses are listed under the requested account, filtered by term, 100 per page."""
        canvas = _mock_canvas(courses_by_term={}, assignments_by_course={})
        job = _submit(canvas, {"terms": [101], "account_id": 42})
        await job._task
        canvas.get_paginated_json.assert_any_await(
            "/api/v1/accounts/42/courses",
            params={"enrollment_term_id": 101, "per_page": 100},
        )

    async def test_account_defaults_to_canvas_account_id(self):
        """Without account_id the shared CANVAS_ACCOUNT_ID is used."""
        canvas = _mock_canvas(courses_by_term={}, assignments_by_course={})
        job = _submit(canvas, {"terms": [101]})
        await job._task
        path = canvas.get_paginated_json.await_args_list[0].args[0]
        assert path == "/api/v1/accounts/1/courses"

    async def test_one_course_failure_does_not_abort_batch(self):
        """A generic error in one course leaves the other course's rows in the result."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(1, "A-1"), _course(2, "A-2")]},
            assignments_by_course={2: [_assignment(60, WRITING_URL)]},
        )

        async def flaky_get_paginated_json(path, params=None):
            """Fail course 1's assignments; answer everything else normally."""
            if "/assignments" in path and "/1/" in path:
                raise RuntimeError("Canvas 500")
            if "courses" in path and "/assignments" not in path:
                return [_course(1, "A-1"), _course(2, "A-2")]
            course_id = int(path.split("/")[4])
            return {2: [_assignment(60, WRITING_URL)]}.get(course_id, [])

        canvas.get_paginated_json.side_effect = flaky_get_paginated_json

        job = _submit(canvas, {"terms": [101]})
        await job._task

        assert job.error is None
        assert job.result["stats"]["assignments_found"] == 1

    @pytest.mark.parametrize("exc", [
        CanvasApiError("Forbidden", status_code=403),
        CanvasApiError("Server error", status_code=502, is_transient=True),
        httpx.ConnectTimeout("timed out"),
    ])
    async def test_failed_course_reported_in_stats_and_warning(self, exc):
        """A 403, 5xx or timeout on one course is listed in courses_failed and warned about."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(1, "A-1"), _course(2, "A-2")]},
            assignments_by_course={2: [_assignment(60, WRITING_URL)]},
        )
        base = canvas.get_paginated_json.side_effect

        async def failing(path, params=None):
            """Raise the parametrized error for course 1's assignments only."""
            if path == "/api/v1/courses/1/assignments":
                raise exc
            return await base(path, params=params)

        canvas.get_paginated_json.side_effect = failing
        job = _submit(canvas, {"terms": [101]})
        events = [e async for e in job.stream()]

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["courses_failed"] == ["A-1"]
        assert job.result["stats"]["assignments_found"] == 1
        warnings = [e.data["message"] for e in events if e.type == "warning"]
        assert any("A-1" in w for w in warnings)

    async def test_failed_course_without_sis_id_uses_canvas_id(self):
        """A failing course with no SIS ID is named by its Canvas id."""
        canvas = _mock_canvas(courses_by_term={101: [_course(77, None)]}, assignments_by_course={})

        async def failing(path, params=None):
            """List one course, then fail its assignment fetch."""
            if "/assignments" in path:
                raise CanvasApiError("nope", status_code=404)
            return [_course(77, None)]

        canvas.get_paginated_json.side_effect = failing
        job = _submit(canvas, {"terms": [101]})
        await job._task
        assert job.result["stats"]["courses_failed"] == ["77"]

    async def test_one_term_failure_does_not_abort_scan(self):
        """If one term's course list fails, the other terms are still scanned."""
        canvas = _mock_canvas(
            courses_by_term={102: [_course(2, "A-2")]},
            assignments_by_course={2: [_assignment(60, WRITING_URL)]},
        )
        base = canvas.get_paginated_json.side_effect

        async def failing(path, params=None):
            """Fail the course listing for term 101 only."""
            if (params or {}).get("enrollment_term_id") == 101:
                raise CanvasApiError("Server error", status_code=500, is_transient=True)
            return await base(path, params=params)

        canvas.get_paginated_json.side_effect = failing
        job = _submit(canvas, {"terms": [101, 102]})
        events = [e async for e in job.stream()]

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["terms_failed"] == [101]
        assert job.result["stats"]["terms_scanned"] == 1
        assert job.result["stats"]["assignments_found"] == 1
        assert any(e.type == "warning" and "101" in e.data["message"] for e in events)

    async def test_all_terms_failing_fails_the_job(self):
        """When no term can be listed (e.g. bad token), the job fails instead of reporting zero results."""
        canvas = AsyncMock()
        canvas.get_paginated_json.side_effect = CanvasApiError("Unauthorized", status_code=401)
        job = _submit(canvas, {"terms": [101, 102]})
        await job._task
        assert job.status == JobStatus.FAILED
        assert "Unauthorized" in job.error

    async def test_no_matches_emits_warning(self):
        """A scan with no Clarity assignments ends with a warning event."""
        canvas = _mock_canvas(courses_by_term={101: [_course(1, "A-1")]}, assignments_by_course={})
        job = _submit(canvas, {"terms": [101]})
        events = [e async for e in job.stream()]
        assert any(e.type == "warning" for e in events)

    async def test_no_courses_completes_with_zero_counts(self):
        """Terms with no courses finish cleanly with zero counts and no course progress."""
        canvas = _mock_canvas(courses_by_term={101: []}, assignments_by_course={})
        job = _submit(canvas, {"terms": [101]})
        events = [e async for e in job.stream()]
        assert job.result["rows"] == []
        assert job.result["stats"]["courses_found"] == 0
        assert not any(e.type == "progress" and e.data.get("phase") == "courses" for e in events)

    async def test_progress_events_emitted_per_term_and_course(self):
        """Progress is reported for each term listed and each course scanned."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(1, "A-1")]},
            assignments_by_course={1: []},
        )
        job = _submit(canvas, {"terms": [101]})
        events = [e async for e in job.stream()]
        progress = [e for e in events if e.type == "progress"]
        assert any(e.data.get("phase") == "terms" for e in progress)
        assert any(e.data.get("phase") == "courses" for e in progress)

    async def test_course_progress_reaches_100_percent(self):
        """The last course progress event reports every course done at 100%."""
        canvas = _mock_canvas(
            courses_by_term={101: [_course(i, f"A-{i}") for i in range(1, 4)]},
            assignments_by_course={},
        )
        job = _submit(canvas, {"terms": [101]})
        events = [e async for e in job.stream()]
        last = [e for e in events if e.type == "progress" and e.data["phase"] == "courses"][-1]
        assert last.data["completed"] == 3
        assert last.data["total"] == 3
        assert last.data["pct"] == 100

    async def test_concurrency_limits_simultaneous_course_scans(self):
        """No more than `concurrency` courses are fetched at the same time."""
        in_flight = 0
        peak = 0

        async def slow(path, params=None):
            """List five courses; each assignment fetch yields so overlap is observable."""
            nonlocal in_flight, peak
            if "/assignments" not in path:
                return [_course(i, f"A-{i}") for i in range(1, 6)]
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.01)
            in_flight -= 1
            return []

        canvas = AsyncMock()
        canvas.get_paginated_json.side_effect = slow
        job = _submit(canvas, {"terms": [101], "concurrency": 2})
        await job._task
        assert peak == 2

    async def test_cancel_stops_the_scan(self):
        """Cancelling mid-scan ends the job as CANCELLED with a cancelled event."""
        started = asyncio.Event()

        async def hang(path, params=None):
            """List one course, then block forever on its assignments."""
            if "/assignments" not in path:
                return [_course(1, "A-1")]
            started.set()
            await asyncio.sleep(60)
            return []

        canvas = AsyncMock()
        canvas.get_paginated_json.side_effect = hang
        job = _submit(canvas, {"terms": [101]})
        await started.wait()
        assert job.cancel() is True
        events = [e async for e in job.stream()]
        assert job.status == JobStatus.CANCELLED
        assert events[-1].type == "cancelled"

    async def test_beta_env_builds_separate_client(self, monkeypatch):
        """env=beta scans through a client built from the beta credentials, not the injected one."""
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.canvas.test")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-tok")

        built_with = {}
        beta_canvas = _mock_canvas(courses_by_term={101: []}, assignments_by_course={})

        def fake_client(**kwargs):
            """Capture the beta client's constructor arguments."""
            built_with.update(kwargs)
            return beta_canvas

        monkeypatch.setattr("tools.tii_clarity_courses.orchestration.CanvasClient", fake_client)

        live_canvas = _mock_canvas(courses_by_term={101: [_course(1, "A-1")]}, assignments_by_course={})

        job = _submit(live_canvas, {"terms": [101], "env": "beta"})
        await job._task
        assert job.result["stats"]["env"] == "beta"
        # the injected `live_canvas` mock should not have been used at all,
        # since env="beta" builds a separate client via CanvasClient(...)
        live_canvas.get_paginated_json.assert_not_awaited()
        beta_canvas.get_paginated_json.assert_awaited()
        assert built_with["base_url"] == "https://beta.canvas.test"
        assert built_with["token"] == "beta-tok"
        assert built_with["http_client"] is live_canvas.http_client

    async def test_beta_env_without_credentials_fails_job(self, monkeypatch):
        """Choosing beta with no beta credentials fails the job with a config error."""
        monkeypatch.delenv("CANVAS_BASE_URL_BETA", raising=False)
        monkeypatch.delenv("CANVAS_TOKEN_BETA", raising=False)
        canvas = _mock_canvas(courses_by_term={}, assignments_by_course={})
        job = _submit(canvas, {"terms": [101], "env": "beta"})
        await job._task
        assert job.status == JobStatus.FAILED
        assert "CANVAS_BASE_URL_BETA" in job.error
