"""Unit tests for the publish_courses orchestration function."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry
from tools.publish_courses.exceptions import TermResolutionError
from tools.publish_courses.orchestration import run_publish_courses

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Builds a CanvasClient whose HTTP calls all go to `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _course(id, name, sis_course_id=None, workflow_state="unpublished",
            total_students=0, teachers=None):
    """Makes a minimal Canvas course dict for test responses."""
    return {
        "id": id, "name": name, "sis_course_id": sis_course_id,
        "workflow_state": workflow_state, "total_students": total_students,
        "teachers": teachers or [],
    }


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Sets the Canvas env vars the orchestrator reads, for every test."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)


def _handler_for(term_id=1, term_name="Fall 2026", courses=None, publish_ok=True):
    """Builds a fake Canvas that serves one term, a course list, and course writes."""
    courses = courses or []

    def handler(request):
        """Routes each request to a canned terms, courses, or write response."""
        url = str(request.url)
        if "/terms" in url:
            return httpx.Response(200, json=[{"id": term_id, "name": term_name}])
        if request.method == "PUT" and "/courses/" in url:
            if publish_ok:
                return httpx.Response(200, json={"id": 1})
            return httpx.Response(400, json={"errors": ["locked"]})
        if "/courses" in url:
            return httpx.Response(200, json=courses)
        raise AssertionError(f"unexpected request: {request.method} {url}")

    return handler


class TestBasicRun:
    async def test_dry_run_makes_zero_write_calls_and_reports_would_send(self):
        """A dry run sends no writes to Canvas and marks rows dry_run."""
        put_calls = []

        def handler(request):
            """Fake Canvas that records any PUT so the test can check there were none."""
            url = str(request.url)
            if "/terms" in url:
                return httpx.Response(200, json=[{"id": 1, "name": "Fall 2026"}])
            if request.method == "PUT":
                put_calls.append(url)
                return httpx.Response(200, json={"id": 1})
            if "/courses" in url:
                return httpx.Response(200, json=[
                    _course(1, "A", total_students=5, workflow_state="unpublished"),
                ])
            raise AssertionError(url)

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "publish", "dry_run": True}, canvas=canvas,
            ),
        )
        await job._task

        assert put_calls == []
        assert job.result["rows"][0]["status"] == "dry_run"
        assert job.result["stats"]["dry_run"] is True

    async def test_real_publish_run_reports_counts(self):
        """A real run reports one success and two skips for the expected courses."""
        courses = [
            _course(1, "Has students", total_students=5),
            _course(2, "Empty", total_students=0, teachers=[]),
            _course(3, "Already published", workflow_state="available"),
        ]
        canvas = _canvas_with_handler(_handler_for(courses=courses))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "publish", "dry_run": False}, canvas=canvas,
            ),
        )
        await job._task

        assert job.result["stats"]["counts"] == {"success": 1, "skipped": 2}
        assert job.result["stats"]["term_name"] == "Fall 2026"
        assert job.result["stats"]["matched_filter"] == 3

    async def test_modality_filter_excludes_non_matching_courses(self):
        """The online filter drops on-ground courses but still counts them in total_in_term."""
        courses = [
            _course(1, "Online", sis_course_id="202610-PHL-OL-1", total_students=5),
            _course(2, "On ground", sis_course_id="202610-PHL-A-1", total_students=5),
        ]
        canvas = _canvas_with_handler(_handler_for(courses=courses))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "publish", "modality": "online", "dry_run": True},
                canvas=canvas,
            ),
        )
        await job._task

        assert job.result["stats"]["matched_filter"] == 1
        assert job.result["stats"]["total_in_term"] == 2
        assert len(job.result["rows"]) == 1
        assert job.result["rows"][0]["course_id"] == 1

    async def test_failed_courses_do_not_abort_batch_and_emit_warning(self):
        """A rejected course is marked failed, the job still succeeds, and a warning is sent."""
        courses = [_course(1, "Locked", workflow_state="available")]
        canvas = _canvas_with_handler(_handler_for(courses=courses, publish_ok=False))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "unpublish", "dry_run": False}, canvas=canvas,
            ),
        )
        events = [e async for e in job.stream()]

        assert job.status.value == "succeeded"
        assert job.result["rows"][0]["status"] == "failed"
        assert any(e.type == "warning" for e in events)

    async def test_bad_term_id_fails_the_job_not_the_request(self):
        """An unknown term id fails the job with a message naming the id."""
        canvas = _canvas_with_handler(_handler_for(term_id=1, term_name="Fall 2026"))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 999, "action": "publish", "dry_run": True}, canvas=canvas,
            ),
        )
        await job._task

        assert job.status.value == "failed"
        assert "999" in job.error

    async def test_no_courses_in_term_produces_empty_rows(self):
        """A term with no courses finishes with empty rows."""
        canvas = _canvas_with_handler(_handler_for(courses=[]))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "publish", "dry_run": True}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["rows"] == []
        assert job.result["stats"]["matched_filter"] == 0

    async def test_progress_events_emitted_during_apply(self):
        """One progress event is sent per course processed."""
        courses = [_course(i, f"C{i}", total_students=1) for i in range(1, 4)]
        canvas = _canvas_with_handler(_handler_for(courses=courses))
        registry = JobRegistry()
        job = registry.submit(
            tool="publish_courses",
            work=lambda j: run_publish_courses(
                j, {"term_id": 1, "action": "publish", "dry_run": True}, canvas=canvas,
            ),
        )
        events = [e async for e in job.stream()]
        progress_events = [e for e in events if e.type == "progress" and "completed" in e.data]
        assert len(progress_events) == 3
        assert progress_events[-1].data["completed"] == 3
        assert progress_events[-1].data["total"] == 3


def _submit(canvas, request_data):
    """Starts run_publish_courses as a job on a fresh registry."""
    registry = JobRegistry()
    return registry.submit(
        tool="publish_courses",
        work=lambda j: run_publish_courses(j, request_data, canvas=canvas),
    )


class TestFiltersAndOptions:
    async def test_onground_filter_keeps_courses_without_sis_id(self):
        """The on-ground filter keeps courses that have no SIS id."""
        courses = [
            _course(1, "Online", sis_course_id="202610-PHL-OL-1", total_students=5),
            _course(2, "On ground", sis_course_id="202610-PHL-A-1", total_students=5),
            _course(3, "Sandbox", sis_course_id=None, total_students=5),
        ]
        job = _submit(_canvas_with_handler(_handler_for(courses=courses)),
                      {"term_id": 1, "action": "publish", "modality": "onground", "dry_run": True})
        await job._task
        assert sorted(r["course_id"] for r in job.result["rows"]) == [2, 3]

    async def test_custom_online_sis_pattern_overrides_default(self):
        """A custom online_sis_pattern replaces the default -OL- rule."""
        courses = [
            _course(1, "Default-style", sis_course_id="202610-PHL-OL-1", total_students=5),
            _course(2, "Custom-style", sis_course_id="WEB-PHL-212", total_students=5),
        ]
        job = _submit(_canvas_with_handler(_handler_for(courses=courses)), {
            "term_id": 1, "action": "publish", "modality": "online", "dry_run": True,
            "online_sis_pattern": r"^WEB-",
        })
        await job._task
        assert [r["course_id"] for r in job.result["rows"]] == [2]

    async def test_term_name_resolves_and_is_reported(self):
        """A term picked by name is resolved and reported with Canvas's spelling."""
        job = _submit(_canvas_with_handler(_handler_for(term_id=7, term_name="Spring 2027")),
                      {"term_name": "spring 2027", "action": "publish", "dry_run": True})
        await job._task
        assert job.result["stats"]["term_id"] == 7
        assert job.result["stats"]["term_name"] == "Spring 2027"

    async def test_request_account_id_used_for_canvas_paths(self):
        """An account_id in the request is used for every Canvas call."""
        paths = []

        def handler(request):
            """Fake Canvas that records each request path."""
            paths.append(request.url.path)
            if "/terms" in request.url.path:
                return httpx.Response(200, json=[{"id": 1, "name": "Fall 2026"}])
            return httpx.Response(200, json=[])

        job = _submit(_canvas_with_handler(handler),
                      {"account_id": 55, "term_id": 1, "action": "publish", "dry_run": True})
        await job._task
        assert paths == ["/api/v1/accounts/55/terms", "/api/v1/accounts/55/courses"]

    async def test_stats_shape_for_unpublish_run(self):
        """Stats report the action, filter, dry_run flag and counts for the run."""
        courses = [_course(1, "A", workflow_state="available")]
        job = _submit(_canvas_with_handler(_handler_for(courses=courses)),
                      {"term_id": 1, "action": "unpublish", "modality": "all", "dry_run": False})
        await job._task
        stats = job.result["stats"]
        assert stats["action"] == "unpublish"
        assert stats["modality_filter"] == "all"
        assert stats["dry_run"] is False
        assert stats["counts"] == {"success": 1}
        assert "metrics" in job.result


class TestConcurrencyAndEvents:
    async def test_concurrency_limits_in_flight_writes(self, monkeypatch):
        """No more than `concurrency` course writes are in flight at once."""
        monkeypatch.setattr("tools.publish_courses.orchestration.DEFAULT_CONCURRENCY", 2)
        in_flight = 0
        peak = 0

        async def handler(request):
            """Fake Canvas that tracks how many writes are running at the same time."""
            nonlocal in_flight, peak
            url = str(request.url)
            if "/terms" in url:
                return httpx.Response(200, json=[{"id": 1, "name": "Fall 2026"}])
            if request.method == "PUT":
                in_flight += 1
                peak = max(peak, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return httpx.Response(200, json={"id": 1})
            return httpx.Response(200, json=[_course(i, f"C{i}", total_students=1) for i in range(1, 9)])

        job = _submit(_canvas_with_handler(handler),
                      {"term_id": 1, "action": "publish", "dry_run": False})
        await job._task
        assert job.result["stats"]["counts"] == {"success": 8}
        assert peak == 2

    async def test_no_warning_when_nothing_failed(self):
        """No warning event is sent when every course succeeds."""
        courses = [_course(1, "A", total_students=1)]
        job = _submit(_canvas_with_handler(_handler_for(courses=courses)),
                      {"term_id": 1, "action": "publish", "dry_run": False})
        events = [e async for e in job.stream()]
        assert not any(e.type == "warning" for e in events)

    async def test_partial_failure_keeps_successes(self):
        """One failed course doesn't stop the others, and exactly one warning is sent."""
        def handler(request):
            """Fake Canvas that rejects the write for course 2 only."""
            url = str(request.url)
            if "/terms" in url:
                return httpx.Response(200, json=[{"id": 1, "name": "Fall 2026"}])
            if request.method == "PUT":
                if url.endswith("/courses/2"):
                    return httpx.Response(400, json={"errors": ["has submissions"]})
                return httpx.Response(200, json={"id": 1})
            return httpx.Response(200, json=[
                _course(i, f"C{i}", workflow_state="available") for i in (1, 2, 3)
            ])

        job = _submit(_canvas_with_handler(handler),
                      {"term_id": 1, "action": "unpublish", "dry_run": False})
        events = [e async for e in job.stream()]
        by_id = {r["course_id"]: r["status"] for r in job.result["rows"]}
        assert by_id == {1: "success", 2: "failed", 3: "success"}
        warnings = [e for e in events if e.type == "warning"]
        assert len(warnings) == 1
        assert warnings[0].data["message"].startswith("1 course(s) failed")

    async def test_progress_desc_says_previewing_on_dry_run(self):
        """Dry-run progress messages say 'Previewing' and reach 100%."""
        courses = [_course(1, "A", total_students=1)]
        job = _submit(_canvas_with_handler(_handler_for(courses=courses)),
                      {"term_id": 1, "action": "publish", "dry_run": True})
        events = [e async for e in job.stream()]
        apply_events = [e for e in events if e.type == "progress" and "desc" in e.data]
        assert apply_events[-1].data["desc"] == "Previewing publish (1/1)"
        assert apply_events[-1].data["pct"] == 100

    async def test_no_per_course_progress_when_term_is_empty(self):
        """An empty term sends a start event but no per-course progress."""
        job = _submit(_canvas_with_handler(_handler_for(courses=[])),
                      {"term_id": 1, "action": "publish", "dry_run": True})
        events = [e async for e in job.stream()]
        assert [e for e in events if e.type == "progress" and "completed" in e.data] == []
        assert events[0].type == "start"

    async def test_courses_fetch_failure_fails_the_job(self):
        """A Canvas error while listing courses fails the whole job."""
        def handler(request):
            """Fake Canvas that serves the term but refuses the course list."""
            if "/terms" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "name": "Fall 2026"}])
            return httpx.Response(403, json={"errors": [{"message": "forbidden"}]})

        job = _submit(_canvas_with_handler(handler),
                      {"term_id": 1, "action": "publish", "dry_run": True})
        await job._task
        assert job.status.value == "failed"
        assert job.result is None
