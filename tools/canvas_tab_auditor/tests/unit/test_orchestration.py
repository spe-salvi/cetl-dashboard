"""Unit tests for the tab-audit orchestration function."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.canvas_tab_auditor.orchestration import run_tab_audit

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose requests go to `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _course(id, term_id=100):
    """Return a Canvas course JSON object for the given ID and term."""
    return {
        "id": id, "sis_course_id": f"S{id}", "name": f"Course {id}",
        "course_code": f"C{id}", "enrollment_term_id": term_id,
    }


@pytest.fixture(autouse=True)
def canvas_account_id(monkeypatch):
    """Give every test a Canvas account, URL, and token in the environment."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)


class TestEmptyCoursesStatsShape:
    """The bug found during review: empty-courses stats must match the populated shape."""

    async def test_stats_shape_matches_populated_path(self):
        """An empty run returns the same stats keys as a populated one."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])  # no courses at all

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "LockDown Browser"}, canvas=canvas,
            ),
        )
        await job._task

        stats = job.result["stats"]
        assert stats.keys() == {
            "tool_name", "total_courses", "courses_enabled",
            "courses_disabled", "errors", "success_rate",
        }

    async def test_tool_name_present_even_with_no_courses(self):
        """The tool name is in the stats even when no courses matched."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "Zoom"}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["stats"]["tool_name"] == "Zoom"

    async def test_success_rate_is_zero_not_missing(self):
        """An empty run reports a success rate of 0.0."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "Zoom"}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["stats"]["success_rate"] == 0.0

    async def test_empty_rows_list(self):
        """An empty run returns an empty rows list."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "Zoom"}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["rows"] == []


class TestPopulatedRun:
    async def test_rows_and_stats_consistent(self):
        """Row count and stats counts agree for a mixed run."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(1), _course(2)])
            if "/courses/1/tabs" in url:
                return httpx.Response(200, json=[{"label": "Zoom"}])
            if "/courses/2/tabs" in url:
                return httpx.Response(200, json=[{"label": "Other"}])
            return httpx.Response(404)

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "Zoom"}, canvas=canvas,
            ),
        )
        await job._task

        assert len(job.result["rows"]) == 2
        assert job.result["stats"]["total_courses"] == 2
        assert job.result["stats"]["courses_enabled"] == 1
        assert job.result["stats"]["courses_disabled"] == 1

    async def test_rows_sorted_by_course_name(self):
        """Rows come back sorted by course name, not completion order."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[
                    {"id": 1, "sis_course_id": "S1", "name": "Zebra", "course_code": "Z1", "enrollment_term_id": 100},
                    {"id": 2, "sis_course_id": "S2", "name": "Apple", "course_code": "A1", "enrollment_term_id": 100},
                ])
            return httpx.Response(200, json=[{"label": "X"}])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "X"}, canvas=canvas,
            ),
        )
        await job._task

        names = [r["course_name"] for r in job.result["rows"]]
        assert names == ["Apple", "Zebra"]

    async def test_term_ids_passed_through(self):
        """term_ids from the request limits which courses are audited."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[
                    _course(1, term_id=100), _course(2, term_id=200),
                ])
            return httpx.Response(200, json=[{"label": "X"}])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "X", "term_ids": [100]}, canvas=canvas,
            ),
        )
        await job._task

        assert job.result["stats"]["total_courses"] == 1

    async def test_metrics_present_in_result(self):
        """The result includes a metrics snapshot."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "X"}, canvas=canvas,
            ),
        )
        await job._task
        assert "metrics" in job.result


class TestProgressEvents:
    async def test_start_and_progress_events_emitted(self):
        """A run emits start and progress events and ends with result."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(i) for i in range(1, 4)])
            return httpx.Response(200, json=[{"label": "X"}])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="canvas_tab_auditor",
            work=lambda j: run_tab_audit(
                j, {"tool_name": "X"}, canvas=canvas,
            ),
        )
        events = [e async for e in job.stream()]
        types = [e.type for e in events]
        assert "start" in types
        assert "progress" in types
        assert types[-1] == "result"

    async def test_progress_throttled_to_about_twenty_updates(self):
        """A 100-course run emits the initial 0% event plus one every 5%, not one per course."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(i) for i in range(1, 101)])
            return httpx.Response(200, json=[{"label": "X"}])

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        progress = [e.data for e in [e async for e in job.stream()] if e.type == "progress"]

        assert len(progress) == 21
        assert progress[0]["completed"] == 0
        assert progress[-1] == {
            "completed": 100, "total": 100, "pct": 100, "desc": 'Auditing for "X"',
        }

    async def test_final_progress_event_when_total_not_multiple_of_step(self):
        """With 45 courses (step 2), the last course still produces a 100% event."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(i) for i in range(1, 46)])
            return httpx.Response(200, json=[{"label": "X"}])

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        progress = [e.data for e in [e async for e in job.stream()] if e.type == "progress"]

        assert progress[-1]["completed"] == 45
        assert progress[-1]["pct"] == 100

    async def test_empty_run_emits_start_then_result_only(self):
        """With no courses there is nothing to audit, so no progress events are sent."""
        job = _submit(_canvas_with_handler(lambda r: httpx.Response(200, json=[])), {"tool_name": "X"})
        types = [e.type async for e in job.stream()]
        assert types == ["start", "result"]


def _submit(canvas, request_data):
    """Submit run_tab_audit as a job on a fresh registry and return the job."""
    return JobRegistry().submit(
        tool="canvas_tab_auditor",
        work=lambda j: run_tab_audit(j, request_data, canvas=canvas),
    )


class TestErrorsAndFailures:
    async def test_course_error_counted_and_success_rate_rounded(self, monkeypatch):
        """One failing course out of three is an ERROR row and success_rate is 66.7."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(1), _course(2), _course(3)])
            if "/courses/2/tabs" in url:
                return httpx.Response(404, text="gone")
            return httpx.Response(200, json=[{"label": "X"}])

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        await job._task

        stats = job.result["stats"]
        assert stats["errors"] == 1
        assert stats["courses_enabled"] == 2
        assert stats["success_rate"] == 66.7
        error_rows = [r for r in job.result["rows"] if r["status"] == "Error"]
        assert [r["course_id"] for r in error_rows] == [2]

    async def test_course_listing_failure_fails_the_job(self):
        """If Canvas rejects the course listing, the job ends FAILED with the error."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(401, json={"errors": [{"message": "Invalid access token."}]})

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        events = [e async for e in job.stream()]

        assert job.status == JobStatus.FAILED
        assert events[-1].type == "error"
        assert "401" in events[-1].data["error"]

    async def test_lists_courses_from_configured_account(self, monkeypatch):
        """The account ID comes from CANVAS_ACCOUNT_ID."""
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "77")
        paths = []

        def handler(request):
            """Fake Canvas server for this test."""
            paths.append(request.url.path)
            return httpx.Response(200, json=[])

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        await job._task
        assert paths == ["/api/v1/accounts/77/courses"]

    async def test_counters_recorded_in_metrics(self):
        """The run's counts are also stored in the metrics snapshot's counters."""
        def handler(request):
            """Fake Canvas server for this test."""
            url = str(request.url)
            if "/courses" in url and "/tabs" not in url:
                return httpx.Response(200, json=[_course(1), _course(2)])
            if "/courses/1/tabs" in url:
                return httpx.Response(200, json=[{"label": "X"}])
            return httpx.Response(200, json=[])

        job = _submit(_canvas_with_handler(handler), {"tool_name": "X"})
        await job._task
        assert job.result["metrics"]["counters"] == {
            "total_courses": 2, "courses_enabled": 1, "courses_disabled": 1, "errors": 0,
        }
