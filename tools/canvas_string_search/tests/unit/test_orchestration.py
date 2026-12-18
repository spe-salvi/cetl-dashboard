"""Unit tests for the canvas_string_search orchestration function (batching, stats, events)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry
from tools.canvas_string_search.orchestration import run_string_search

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP requests are answered by `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Point the shared settings at a fake Canvas and clear any custom library list."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)
    monkeypatch.delenv("LIBRARY_SEARCH_STRINGS", raising=False)


def _known_courses(mapping: dict[str, int]):
    """Handler that resolves a fixed set of SIS IDs, 404s the rest, and has one 'ohiolink' assignment."""

    def handler(request):
        """Answer one fake Canvas request."""
        url = str(request.url)
        if "sis_course_id" in url:
            sis = url.split("sis_course_id:")[-1]
            if sis in mapping:
                return httpx.Response(200, json={"id": mapping[sis]})
            return httpx.Response(404, json={})
        if "assignments" in url:
            return httpx.Response(200, json=[
                {"name": "A", "description": "ohiolink here", "html_url": "u"},
            ])
        return httpx.Response(200, json=[])

    return handler


def _submit(canvas, request_data):
    """Submit run_string_search as a job on a fresh registry and return the job."""
    registry = JobRegistry()
    return registry.submit(
        tool="canvas_string_search",
        work=lambda j: run_string_search(j, request_data, canvas=canvas),
    )


def _string_request(*sis_ids, term="ohiolink", **extra):
    """Build a string-mode request body for the given SIS IDs."""
    return {"course_sis_ids": list(sis_ids), "search_type": "string", "search_string": term, **extra}


class TestBasicRun:
    async def test_string_mode_single_course(self):
        """One course with one matching assignment produces one row and found=1."""
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42}))
        job = _submit(canvas, _string_request("ETH-101"))
        await job._task

        assert job.result["stats"]["courses_found"] == 1
        assert job.result["stats"]["items_found"] == 1
        assert job.result["rows"][0]["course_sis_id"] == "ETH-101"

    async def test_library_mode_searches_all_configured_terms(self):
        """Library mode searches every default library fragment."""
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42}))
        job = _submit(canvas, {"course_sis_ids": ["ETH-101"], "search_type": "library"})
        await job._task

        assert job.result["stats"]["search_type"] == "library"
        assert len(job.result["stats"]["search_terms"]) == 5
        assert "ohiolink" in job.result["stats"]["search_terms"]

    async def test_library_mode_rows_are_tagged_with_the_matching_term(self):
        """Each library-mode row names the fragment that matched it."""
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42}))
        job = _submit(canvas, {"course_sis_ids": ["ETH-101"], "search_type": "library"})
        await job._task

        assert [r["search_term"] for r in job.result["rows"]] == ["ohiolink"]

    async def test_multi_course_batch(self):
        """Every requested course is searched and its rows collected."""
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42, "PHL-212": 43}))
        job = _submit(canvas, _string_request("ETH-101", "PHL-212"))
        await job._task

        assert job.result["stats"]["courses_requested"] == 2
        assert job.result["stats"]["courses_found"] == 2
        assert len(job.result["rows"]) == 2

    async def test_one_bad_sis_id_does_not_abort_batch(self):
        """An unknown SIS ID is listed as not found and a warning is emitted; the job still succeeds."""
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42}))
        job = _submit(canvas, _string_request("ETH-101", "BOGUS"))
        events = [e async for e in job.stream()]

        assert job.status.value == "succeeded"
        assert job.result["stats"]["courses_found"] == 1
        assert job.result["stats"]["courses_not_found"] == ["BOGUS"]
        assert any(e.type == "warning" for e in events)

    async def test_custom_library_strings_env_respected(self, monkeypatch):
        """LIBRARY_SEARCH_STRINGS replaces the default fragment list."""
        monkeypatch.setenv("LIBRARY_SEARCH_STRINGS", "customterm1, customterm2")
        canvas = _canvas_with_handler(_known_courses({"ETH-101": 42}))
        job = _submit(canvas, {"course_sis_ids": ["ETH-101"], "search_type": "library"})
        await job._task

        assert job.result["stats"]["search_terms"] == ["customterm1", "customterm2"]

    async def test_progress_events_emitted_per_course(self):
        """One progress event is emitted per course, ending at completed == total."""
        canvas = _canvas_with_handler(_known_courses({"A": 1, "B": 2, "C": 3}))
        job = _submit(canvas, _string_request("A", "B", "C"))
        events = [e async for e in job.stream()]
        progress = [e for e in events if e.type == "progress"]
        assert len(progress) == 3
        assert progress[-1].data["completed"] == 3
        assert progress[-1].data["total"] == 3
        assert progress[-1].data["pct"] == 100
        assert [p.data["pct"] for p in progress] == [33, 67, 100]

    async def test_start_event_names_course_count(self):
        """The first event is 'start' and says how many courses will be searched."""
        canvas = _canvas_with_handler(_known_courses({"A": 1, "B": 2}))
        job = _submit(canvas, _string_request("A", "B"))
        events = [e async for e in job.stream()]
        assert events[0].type == "start"
        assert "2 course(s)" in events[0].data["message"]

    async def test_no_matches_across_all_courses(self):
        """Courses that resolve but contain no matches give zero rows and still count as found."""
        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                return httpx.Response(200, json={"id": 42})
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("ETH-101", term="nomatch"))
        await job._task
        assert job.result["rows"] == []
        assert job.result["stats"]["courses_found"] == 1

    async def test_clean_run_emits_no_warning(self):
        """When every course resolves and searches cleanly, no warning event is emitted."""
        canvas = _canvas_with_handler(_known_courses({"A": 1}))
        job = _submit(canvas, _string_request("A"))
        events = [e async for e in job.stream()]
        assert not any(e.type == "warning" for e in events)
        assert job.result["stats"]["courses_failed"] == []

    async def test_result_includes_metrics_snapshot(self):
        """The job result carries a metrics snapshot alongside rows and stats."""
        canvas = _canvas_with_handler(_known_courses({"A": 1}))
        job = _submit(canvas, _string_request("A"))
        await job._task
        assert isinstance(job.result["metrics"], dict)


class TestRequestHandling:
    async def test_duplicate_sis_ids_are_searched_once(self):
        """A SIS ID entered twice is searched once, so its rows aren't doubled."""
        lookups = []

        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                lookups.append(url)
            return _known_courses({"A": 1})(request)

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("A", "A"))
        await job._task
        assert len(lookups) == 1
        assert job.result["stats"]["courses_requested"] == 1
        assert len(job.result["rows"]) == 1

    async def test_explicit_account_id_is_used_for_lookup(self):
        """A request's account_id overrides CANVAS_ACCOUNT_ID for the SIS lookup."""
        paths = []

        def handler(request):
            paths.append(request.url.path)
            return _known_courses({"A": 1})(request)

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("A", account_id=99))
        await job._task
        assert "/api/v1/accounts/99/courses/sis_course_id:A" in paths

    async def test_default_account_id_comes_from_settings(self):
        """Without an account_id, the lookup uses CANVAS_ACCOUNT_ID."""
        paths = []

        def handler(request):
            paths.append(request.url.path)
            return _known_courses({"A": 1})(request)

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("A"))
        await job._task
        assert "/api/v1/accounts/1/courses/sis_course_id:A" in paths

    async def test_concurrency_limits_courses_in_flight(self, monkeypatch):
        """With concurrency=1, no two courses are being looked up at the same time."""
        monkeypatch.setattr("tools.canvas_string_search.orchestration.DEFAULT_CONCURRENCY", 1)
        in_flight = 0
        peak = 0

        async def handler(request):
            nonlocal in_flight, peak
            if "sis_course_id" in str(request.url):
                in_flight += 1
                peak = max(peak, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return httpx.Response(200, json={"id": 1})
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("A", "B", "C"))
        await job._task
        assert peak == 1


class TestPerCourseFailures:
    async def test_canvas_error_on_one_course_does_not_fail_the_job(self):
        """A 403 for one course marks it failed; the other course's rows are kept and the job succeeds."""
        def handler(request):
            if "sis_course_id:LOCKED" in str(request.url):
                return httpx.Response(403, json={"errors": "unauthorized"})
            return _known_courses({"ETH-101": 42})(request)

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("ETH-101", "LOCKED"))
        events = [e async for e in job.stream()]

        assert job.status.value == "succeeded"
        stats = job.result["stats"]
        assert stats["courses_failed"] == ["LOCKED"]
        assert stats["courses_not_found"] == []
        assert stats["courses_found"] == 1
        assert len(job.result["rows"]) == 1
        warnings = [e.data["message"] for e in events if e.type == "warning"]
        assert any("LOCKED" in w and "error" in w for w in warnings)

    async def test_failed_course_still_emits_progress(self):
        """A course that errors still advances the progress counter."""
        def handler(request):
            return httpx.Response(403, json={"errors": "unauthorized"})

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("X"))
        events = [e async for e in job.stream()]
        progress = [e for e in events if e.type == "progress"]
        assert progress[-1].data["completed"] == 1

    async def test_network_error_on_one_course_is_reported_as_failed(self, monkeypatch):
        """A timeout that outlasts retries marks that course failed instead of crashing the run."""
        monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)

        def handler(request):
            if "sis_course_id:SLOW" in str(request.url):
                raise httpx.ConnectTimeout("timed out", request=request)
            return _known_courses({"OK": 1})(request)

        canvas = _canvas_with_handler(handler)
        job = _submit(canvas, _string_request("OK", "SLOW"))
        await job._task
        assert job.status.value == "succeeded"
        assert job.result["stats"]["courses_failed"] == ["SLOW"]
        assert job.result["stats"]["courses_found"] == 1
