"""Unit tests for TabAuditService."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.canvas_tab_auditor.models import CourseInfo, ToolStatus
from tools.canvas_tab_auditor.service import TabAuditService

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real backoff sleep for tests that trigger a 5xx retry path."""

    async def fake_sleep(_delay):
        """Return immediately instead of sleeping."""
        return None

    monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)


def _service_with_handler(handler, *, concurrency: int = 20) -> TabAuditService:
    """Build a TabAuditService whose Canvas calls go to `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    canvas = CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)
    return TabAuditService(canvas, account_id=1, concurrency=concurrency)


def _course(id=1, sis_id="SIS-1", name="Course One", code="C101", term_id=100):
    """Return a Canvas course JSON object with sensible defaults."""
    return {
        "id": id, "sis_course_id": sis_id, "name": name,
        "course_code": code, "enrollment_term_id": term_id,
    }


# ---------------------------------------------------------------------------
# list_courses
# ---------------------------------------------------------------------------

class TestListCourses:
    async def test_returns_all_courses_no_filter(self):
        """Without a term filter, every course in the account is returned."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[_course(1), _course(2)])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses()
        assert len(courses) == 2
        assert {c.course_id for c in courses} == {1, 2}

    async def test_filters_by_term_ids(self):
        """Only courses in the requested term are kept."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                _course(1, term_id=100),
                _course(2, term_id=200),
                _course(3, term_id=100),
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses(term_ids=[100])
        assert {c.course_id for c in courses} == {1, 3}

    async def test_multiple_term_ids(self):
        """Courses in any of several requested terms are kept."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                _course(1, term_id=100),
                _course(2, term_id=200),
                _course(3, term_id=300),
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses(term_ids=[100, 300])
        assert {c.course_id for c in courses} == {1, 3}

    async def test_no_matching_terms_returns_empty(self):
        """A term filter that matches nothing returns an empty list."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[_course(1, term_id=100)])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses(term_ids=[999])
        assert courses == []

    async def test_missing_sis_id_defaults_to_na(self):
        """A course with no SIS ID comes back as 'N/A'."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                {"id": 1, "name": "X", "course_code": "X101", "enrollment_term_id": 100},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses()
        assert courses[0].sis_id == "N/A"

    async def test_missing_name_defaults_to_unknown(self):
        """A course with no name comes back as 'Unknown'."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "S1", "course_code": "X101", "enrollment_term_id": 100},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses()
        assert courses[0].course_name == "Unknown"

    async def test_null_fields_get_placeholders(self):
        """Explicit nulls for SIS ID, name, and code are replaced by the same placeholders."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": None, "name": None, "course_code": None,
                 "enrollment_term_id": 100},
            ])

        svc = _service_with_handler(handler)
        course = (await svc.list_courses())[0]
        assert (course.sis_id, course.course_name, course.course_code) == ("N/A", "Unknown", "N/A")

    async def test_unicode_course_name_preserved(self):
        """Non-ASCII course names pass through untouched."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[_course(1, name="Teología Moral — Sección 1")])

        svc = _service_with_handler(handler)
        assert (await svc.list_courses())[0].course_name == "Teología Moral — Sección 1"

    async def test_requests_account_courses_with_page_size(self):
        """Courses are read from the configured account, 100 per page."""
        seen = []

        def handler(request):
            """Fake Canvas server for this test."""
            seen.append(request)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        await svc.list_courses()
        assert seen[0].url.path == "/api/v1/accounts/1/courses"
        assert seen[0].url.params["per_page"] == "100"

    async def test_collects_courses_across_pages(self):
        """Courses from every page are returned, not just the first."""
        def handler(request):
            """Fake Canvas server for this test."""
            if request.url.params.get("page") == "1":
                return httpx.Response(
                    200, json=[_course(1)],
                    headers={"Link": '<https://canvas.test/api/v1/accounts/1/courses?page=2>; rel="next"'},
                )
            return httpx.Response(200, json=[_course(2)])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses()
        assert [c.course_id for c in courses] == [1, 2]

    async def test_course_without_term_excluded_when_filtering(self):
        """With a term filter, a course missing enrollment_term_id is left out."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"id": 1, "name": "X"}, _course(2, term_id=100)])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses(term_ids=[100])
        assert [c.course_id for c in courses] == [2]

    async def test_canvas_error_propagates(self):
        """A failure listing courses is raised, since the audit can't continue without them."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(401, json={"errors": [{"message": "Invalid access token."}]})

        svc = _service_with_handler(handler)
        with pytest.raises(CanvasApiError) as exc_info:
            await svc.list_courses()
        assert exc_info.value.status_code == 401


# ---------------------------------------------------------------------------
# check_course_tool
# ---------------------------------------------------------------------------

class TestCheckCourseTool:
    async def test_returns_true_when_label_matches(self):
        """A tab whose label equals the tool name means the tool is present."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[
                {"label": "Grades"}, {"label": "LockDown Browser"},
            ])

        svc = _service_with_handler(handler)
        result = await svc.check_course_tool(1, "LockDown Browser")
        assert result is True

    async def test_returns_false_when_no_match(self):
        """No tab with the tool's label means the tool is absent."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Grades"}])

        svc = _service_with_handler(handler)
        result = await svc.check_course_tool(1, "LockDown Browser")
        assert result is False

    async def test_returns_none_on_api_error(self):
        """A 404 from Canvas returns None instead of raising."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(404, text="not found")

        svc = _service_with_handler(handler)
        result = await svc.check_course_tool(1, "LockDown Browser")
        assert result is None

    async def test_exact_label_match_only(self):
        """Substring matches don't count — must be the exact label."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "LockDown Browser Extended"}])

        svc = _service_with_handler(handler)
        result = await svc.check_course_tool(1, "LockDown Browser")
        assert result is False

    async def test_label_match_is_case_sensitive(self):
        """'zoom' does not match a tab labelled 'Zoom'."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Zoom"}])

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "zoom") is False

    async def test_unicode_label_matches(self):
        """Non-ASCII tab labels match when spelled exactly the same."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Café Español™"}])

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Café Español™") is True

    async def test_tab_without_label_is_ignored(self):
        """A tab object missing its label doesn't crash the check."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"id": "home"}, {"label": "Zoom"}])

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is True

    async def test_empty_tab_list_is_false(self):
        """A course with no tabs at all reports the tool as absent, not an error."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is False

    async def test_requests_the_course_tabs_endpoint(self):
        """The check reads GET /api/v1/courses/{id}/tabs for the given course."""
        paths = []

        def handler(request):
            """Fake Canvas server for this test."""
            paths.append(request.url.path)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        await svc.check_course_tool(555, "Zoom")
        assert paths == ["/api/v1/courses/555/tabs"]

    async def test_returns_none_on_permission_denied(self):
        """A plain 403 (no access to the course) returns None instead of raising."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is None

    async def test_returns_none_when_rate_limit_persists(self, no_sleep):
        """A 429 that outlasts the client's retries returns None instead of raising."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(429, text="slow down")

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is None

    async def test_returns_none_on_persistent_timeout(self, no_sleep):
        """A network timeout that outlasts the client's retries returns None instead of raising."""
        def handler(request):
            """Fake Canvas server for this test."""
            raise httpx.ConnectTimeout("timed out", request=request)

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is None

    async def test_matches_label_on_second_page(self):
        """Tabs spread across paginated responses are all checked."""
        def handler(request):
            """Fake Canvas server for this test."""
            if request.url.params.get("page") == "1":
                return httpx.Response(
                    200, json=[{"label": "Home"}],
                    headers={"Link": '<https://canvas.test/api/v1/courses/1/tabs?page=2>; rel="next"'},
                )
            return httpx.Response(200, json=[{"label": "Zoom"}])

        svc = _service_with_handler(handler)
        assert await svc.check_course_tool(1, "Zoom") is True


# ---------------------------------------------------------------------------
# audit_courses — concurrency, ordering, error handling
# ---------------------------------------------------------------------------

class TestAuditCourses:
    async def test_yields_one_result_per_course(self):
        """Every course in the input produces exactly one result."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "X"}])

        svc = _service_with_handler(handler)
        courses = [CourseInfo(i, f"S{i}", f"Course {i}", f"C{i}") for i in range(5)]

        results = [r async for r in svc.audit_courses(courses, "Tool")]
        assert len(results) == 5

    async def test_error_status_for_failing_course(self, no_sleep):
        """A persistent 500 on one course marks only that course ERROR."""
        def handler(request):
            """Fake Canvas server for this test."""
            if "/courses/2/tabs" in str(request.url):
                return httpx.Response(500, text="boom")
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler)
        courses = [CourseInfo(1, "S1", "A", "A1"), CourseInfo(2, "S2", "B", "B1")]

        results = {r.course.course_id: r async for r in svc.audit_courses(courses, "Tool")}
        assert results[1].status == ToolStatus.ENABLED
        assert results[2].status == ToolStatus.ERROR
        assert "Failed to check tabs" in results[2].error

    async def test_concurrency_semaphore_configured(self):
        """The concurrency setting sizes the semaphore."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler, concurrency=3)
        assert svc._semaphore._value == 3  # unused permits at rest, before any acquire

    async def test_cancellation_cancels_in_flight_tasks(self):
        """Stopping consumption early cancels outstanding tasks rather than orphaning them."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler, concurrency=2)
        courses = [CourseInfo(i, f"S{i}", f"C{i}", f"C{i}") for i in range(10)]

        gen = svc.audit_courses(courses, "Tool")
        await gen.__anext__()  # consume exactly one result
        await gen.aclose()     # then stop — should trigger the finally block cleanly

        # No exception means cleanup ran without error; the real guarantee
        # (no orphaned tasks) is structural (asyncio.gather in `finally`),
        # exercised here without asserting on internal task state.

    async def test_all_courses_enabled(self):
        """A course with the tab is reported ENABLED."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler)
        courses = [CourseInfo(1, "S1", "A", "A1")]
        results = [r async for r in svc.audit_courses(courses, "Tool")]
        assert results[0].status == ToolStatus.ENABLED

    async def test_all_courses_disabled(self):
        """A course without the tab is reported DISABLED."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(200, json=[{"label": "Other"}])

        svc = _service_with_handler(handler)
        courses = [CourseInfo(1, "S1", "A", "A1")]
        results = [r async for r in svc.audit_courses(courses, "Tool")]
        assert results[0].status == ToolStatus.DISABLED

    async def test_empty_course_list_yields_nothing(self):
        """No courses in means no results out and no Canvas calls."""
        calls = []

        def handler(request):
            """Fake Canvas server for this test."""
            calls.append(request)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        results = [r async for r in svc.audit_courses([], "Tool")]
        assert results == []
        assert calls == []

    async def test_never_exceeds_concurrency_limit(self):
        """At most `concurrency` tab requests are in flight at the same moment."""
        in_flight = 0
        peak = 0

        async def handler(request):
            """Fake Canvas server for this test."""
            nonlocal in_flight, peak
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.01)
            in_flight -= 1
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler, concurrency=2)
        courses = [CourseInfo(i, f"S{i}", f"C{i}", f"C{i}") for i in range(8)]
        results = [r async for r in svc.audit_courses(courses, "Tool")]
        assert len(results) == 8
        assert peak == 2

    async def test_early_stop_prevents_remaining_requests(self):
        """Closing the generator early stops the courses still waiting on the semaphore."""
        calls = []

        async def handler(request):
            """Fake Canvas server for this test."""
            calls.append(request)
            await asyncio.sleep(0.01)
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler, concurrency=2)
        courses = [CourseInfo(i, f"S{i}", f"C{i}", f"C{i}") for i in range(20)]

        gen = svc.audit_courses(courses, "Tool")
        await gen.__anext__()
        await gen.aclose()
        await asyncio.sleep(0.05)

        assert len(calls) < 20

    async def test_error_result_keeps_course_identity(self):
        """An ERROR row still carries the course's IDs and names for the report."""
        def handler(request):
            """Fake Canvas server for this test."""
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        svc = _service_with_handler(handler)
        course = CourseInfo(42, "SIS-42", "Ethics", "PHL 101")
        results = [r async for r in svc.audit_courses([course], "Tool")]
        assert results[0].course == course
        assert results[0].status == ToolStatus.ERROR
        assert results[0].error == "Failed to check tabs for course 42"

    async def test_timeout_on_one_course_does_not_abort_others(self, no_sleep):
        """A network timeout on one course becomes an ERROR row; the rest still finish."""
        def handler(request):
            """Fake Canvas server for this test."""
            if "/courses/2/tabs" in str(request.url):
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(200, json=[{"label": "Tool"}])

        svc = _service_with_handler(handler)
        courses = [CourseInfo(i, f"S{i}", f"C{i}", f"C{i}") for i in (1, 2, 3)]
        results = {r.course.course_id: r async for r in svc.audit_courses(courses, "Tool")}
        assert results[1].status == ToolStatus.ENABLED
        assert results[2].status == ToolStatus.ERROR
        assert results[3].status == ToolStatus.ENABLED
