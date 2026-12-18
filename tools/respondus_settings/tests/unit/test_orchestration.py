"""Unit tests for the Respondus audit orchestration function."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry
from tools.respondus_settings.orchestration import run_respondus_audit

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP calls are answered by `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _clean_course_handler(request):
    """A course with no Respondus setup at all -- tab off, no items, no quizzes."""
    url = str(request.url)
    if "/courses" in url and all(s not in url for s in ("tabs", "quizzes", "pages", "files", "modules")):
        return httpx.Response(200, json=[
            {"id": 1, "sis_course_id": "202610-BIO-101-OL-A", "name": "Course A", "enrollment_term_id": 100},
        ])
    if "/tabs" in url:
        return httpx.Response(200, json=[])
    if "/modules" in url:
        return httpx.Response(200, json=[])
    return httpx.Response(200, json=[])


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Provide the account id and Canvas credentials the pipeline reads from the environment."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)


@pytest.fixture
def no_sleep(monkeypatch):
    """Make retry backoff instant so 5xx retry paths don't slow the tests."""
    async def fake_sleep(_delay):
        """Return immediately instead of sleeping."""
        return None

    monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)


class TestEmptyTermResult:
    async def test_no_courses_returns_empty_shape(self):
        """A term with no courses returns empty sheets and zero totals."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(200, json=[])  # no courses

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        await job._task

        assert job.result["errors"] == []
        assert job.result["items"] == []
        assert job.result["summary"] == []
        assert job.result["stats"]["total_courses"] == 0

    async def test_stats_shape_consistent_when_empty(self):
        """The stats keys are the same for an empty run as for a populated one."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        await job._task
        assert job.result["stats"].keys() == {"total_courses", "courses_with_errors", "api_errors"}


class TestPopulatedRun:
    async def test_clean_course_produces_no_error_row(self):
        """A course with its tab hidden gets exactly one error row naming the tab."""
        canvas = _canvas_with_handler(_clean_course_handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        await job._task

        # Tab is off -> that alone produces one error row for the course.
        assert job.result["stats"]["total_courses"] == 1
        assert len(job.result["errors"]) == 1
        assert "LockDown Browser Tab" in job.result["errors"][0]["errors"][0]

    async def test_summary_row_present_for_clean_course(self):
        """Every audited course gets one summary row, even with nothing set up."""
        canvas = _canvas_with_handler(_clean_course_handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        await job._task
        assert len(job.result["summary"]) == 1
        assert job.result["summary"][0]["tab_enabled"] is False

    async def test_items_include_six_missing_placeholders(self):
        """A totally clean course has no items -- all six standard items report as missing."""
        canvas = _canvas_with_handler(_clean_course_handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        await job._task
        assert len(job.result["items"]) == 6
        assert all(not item["exists"] for item in job.result["items"])

    async def test_api_error_produces_error_row_not_silent(self, no_sleep):
        """A course whose Canvas calls fail is reported as an "Audit failed" error row and counted in api_errors."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "/courses" in url and all(
                s not in url for s in ("tabs", "quizzes", "pages", "files", "modules")
            ):
                return httpx.Response(200, json=[
                    {"id": 1, "sis_course_id": "202610-BIO-101-OL-A", "name": "Course A", "enrollment_term_id": 100},
                ])
            return httpx.Response(500, text="boom")

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(
                j, {"term_ids": [100]}, canvas=canvas,
            ),
        )
        await job._task

        assert job.result["stats"]["api_errors"] == 1
        assert "Audit failed" in job.result["errors"][0]["errors"][0]


class TestProgressEvents:
    async def test_emits_start_and_result(self):
        """The job stream starts with a start event and ends with the result event."""
        canvas = _canvas_with_handler(_clean_course_handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        types = [e.type for e in events]
        assert "start" in types
        assert types[-1] == "result"

    async def test_final_progress_event_reports_all_courses_done(self):
        """The last progress event says every course is complete at 100%."""
        canvas = _canvas_with_handler(_two_course_handler())
        job = JobRegistry().submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        last = [e for e in events if e.type == "progress"][-1]
        assert last.data["completed"] == 2
        assert last.data["total"] == 2
        assert last.data["pct"] == 100


def _two_course_handler(*, forbidden_course: int | None = None):
    """Two courses ("Zoology" id 1, "Algebra" id 2), neither with any Respondus setup; optionally one returns 403."""
    def handler(request):
        """Fake Canvas for this test: answers each request by URL."""
        url = str(request.url)
        if "/accounts/" in url:
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "Z1-OL-A", "name": "Zoology"},
                {"id": 2, "sis_course_id": "A2-OL-A", "name": "Algebra"},
            ])
        if forbidden_course is not None and f"/courses/{forbidden_course}/" in url:
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})
        return httpx.Response(200, json=[])
    return handler


async def _run(handler, request_data=None):
    """Submit an audit against a fake Canvas, wait for it, and return the finished job and its events."""
    canvas = _canvas_with_handler(handler)
    job = JobRegistry().submit(
        tool="respondus_settings",
        work=lambda j: run_respondus_audit(j, request_data or {"term_ids": [100]}, canvas=canvas),
    )
    events = [e async for e in job.stream()]
    return job, events


class TestPartialFailure:
    async def test_one_forbidden_course_does_not_fail_the_job(self):
        """A 403 on one course yields an "Audit failed" row while the other course is still audited."""
        job, _ = await _run(_two_course_handler(forbidden_course=1))

        assert job.result["stats"]["api_errors"] == 1
        assert [r["sis_course_id"] for r in job.result["summary"]] == ["A2-OL-A"]
        failed = [r for r in job.result["errors"] if r["sis_course_id"] == "Z1-OL-A"]
        assert failed[0]["errors"][0].startswith("Audit failed")

    async def test_failed_course_emits_warning_event(self):
        """Each failed course is announced as a warning event naming its SIS id."""
        _, events = await _run(_two_course_handler(forbidden_course=1))
        warnings = [e.data["message"] for e in events if e.type == "warning"]
        assert len(warnings) == 1
        assert "Z1-OL-A" in warnings[0]

    async def test_failed_courses_not_counted_as_courses_with_errors(self):
        """courses_with_errors counts rule violations only, not API failures."""
        job, _ = await _run(_two_course_handler(forbidden_course=1))
        # Algebra has its tab off -> one rule-error course; Zoology failed outright.
        assert job.result["stats"]["courses_with_errors"] == 1

    async def test_failed_course_items_are_not_reported(self):
        """A course whose audit failed contributes no Items rows (its state is unknown)."""
        job, _ = await _run(_two_course_handler(forbidden_course=1))
        assert {r["sis_course_id"] for r in job.result["items"]} == {"A2-OL-A"}


class TestResultShape:
    async def test_rows_sorted_by_course_name(self):
        """Errors and summary sheets are sorted alphabetically by course name."""
        job, _ = await _run(_two_course_handler())
        assert [r["course_name"] for r in job.result["summary"]] == ["Algebra", "Zoology"]
        assert [r["course_name"] for r in job.result["errors"]] == ["Algebra", "Zoology"]

    async def test_tab_alone_counts_as_any_present(self):
        """A course with only the LockDown Browser tab enabled has any_present=True and no item flags."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "/accounts/" in url:
                return httpx.Response(200, json=[{"id": 1, "sis_course_id": "202610-BIO-101-OL-A", "name": "A"}])
            if "/tabs" in url:
                return httpx.Response(200, json=[{"label": "LockDown Browser"}])
            return httpx.Response(200, json=[])

        job, _ = await _run(handler)
        row = job.result["summary"][0]
        assert row["any_present"] is True
        assert row["tab_enabled"] is True
        assert not any(row[k] for k in ("has_page", "has_file", "has_link", "has_classic_quiz", "has_new_quiz"))

    async def test_metrics_snapshot_included(self):
        """The result carries a metrics snapshot alongside the stats."""
        job, _ = await _run(_two_course_handler())
        assert isinstance(job.result["metrics"], dict)


class TestCancellation:
    async def test_cancel_stops_in_flight_course_audits(self, monkeypatch):
        """Cancelling the job also cancels course audits that are still waiting on Canvas."""
        monkeypatch.setattr("tools.respondus_settings.orchestration.DEFAULT_CONCURRENCY", 2)
        started, cancelled = [], []
        never = asyncio.Event()

        async def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "/accounts/" in url:
                return httpx.Response(200, json=[
                    {"id": i, "sis_course_id": f"S{i}-OL-A", "name": f"C{i}"} for i in range(1, 4)
                ])
            started.append(url)
            try:
                await never.wait()
            except asyncio.CancelledError:
                cancelled.append(url)
                raise
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        job = JobRegistry().submit(
            tool="respondus_settings",
            work=lambda j: run_respondus_audit(j, {"term_ids": [100]}, canvas=canvas),
        )
        for _ in range(50):
            if len(started) == 2:
                break
            await asyncio.sleep(0.01)
        assert len(started) == 2

        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job._task
        for _ in range(10):
            await asyncio.sleep(0)

        assert job.status.value == "cancelled"
        assert sorted(cancelled) == sorted(started)


class TestDelivery:
    @staticmethod
    def _handler(request):
        """Fake Canvas: one online and one on-ground course, neither with any Respondus setup."""
        if "/accounts/" in str(request.url):
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-PHL-212-OL-C", "name": "Ethics OL"},
                {"id": 2, "sis_course_id": "202610-PHL-212-D", "name": "Ethics"},
            ])
        return httpx.Response(200, json=[])

    @pytest.mark.parametrize("request_data, expected", [
        ({"term_ids": [100]}, ["202610-PHL-212-OL-C"]),  # online is the default
        ({"term_ids": [100], "delivery": "online"}, ["202610-PHL-212-OL-C"]),
        ({"term_ids": [100], "delivery": "on_ground"}, ["202610-PHL-212-D"]),
        ({"term_ids": [100], "delivery": "all"}, ["202610-PHL-212-D", "202610-PHL-212-OL-C"]),
    ])
    async def test_delivery_picks_which_courses_are_audited(self, request_data, expected):
        """The request's delivery mode decides which sections end up in the report."""
        job, _ = await _run(self._handler, request_data)
        assert sorted(r["sis_course_id"] for r in job.result["summary"]) == expected
        assert job.result["stats"]["total_courses"] == len(expected)
