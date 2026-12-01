"""Unit tests for gk_student_activity orchestration (spring-term filter, term resolution, full pipeline)."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.gk_student_activity import parents
from tools.gk_student_activity.exceptions import TermResolutionError
from tools.gk_student_activity.orchestration import resolve_term, run_gk_student_activity, spring_terms

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP calls are answered by ``handler`` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Point shared settings at the fake Canvas and zero out retry backoff sleeps."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)
    monkeypatch.delenv("GK_ACTIVITY_SEARCH_TERM", raising=False)
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


PROFILES = {
    1: {"id": 1, "sortable_name": "Doe, Jane", "sis_user_id": "j1", "email": "j@x.com"},
    2: {"id": 2, "sortable_name": "Roe, Rick", "sis_user_id": "r1", "email": "r@x.com"},
}


def _pipeline_handler(*, terms=None, courses=None, enrollments=None, overrides=None, seen=None):
    """
    One handler covering every endpoint the pipeline touches: terms, account
    courses, per-course enrollments and per-user profile. ``enrollments``
    maps a course id to its enrollment list. ``overrides`` maps a URL
    substring to a callable(request) that answers instead.
    """
    terms = terms if terms is not None else [{"id": 1, "name": "Spring 2027"}]
    courses = courses if courses is not None else [
        {"id": 10, "sis_course_id": "202710-THE-101-GK-A", "name": "Intro Theology"},
        {"id": 20, "sis_course_id": "202710-THE-101-A", "name": "On campus"},
    ]
    enrollments = enrollments if enrollments is not None else {10: [
        {"user_id": 1, "course_id": 10, "enrollment_state": "active", "last_activity_at": None},
        {"user_id": 2, "course_id": 10, "enrollment_state": "active", "last_activity_at": "2027-01-20T10:00:00Z"},
    ]}
    overrides = overrides or {}

    def handler(request):
        """Route one fake request to a canned Canvas response."""
        url = str(request.url)
        if seen is not None:
            seen.append(request.url.path)
        for needle, responder in overrides.items():
            if needle in url:
                return responder(request)
        if "/accounts/1/terms" in url:
            return httpx.Response(200, json=terms)
        if "/accounts/1/courses" in url:
            return httpx.Response(200, json=courses)
        if "/enrollments" in url:
            course_id = int(url.split("/courses/")[1].split("/")[0])
            return httpx.Response(200, json=enrollments.get(course_id, []))
        if "/users/" in url:
            return httpx.Response(200, json=PROFILES[int(url.rstrip("/").rsplit("/", 1)[1])])
        raise AssertionError(f"unexpected request: {request.method} {url}")

    return handler


async def _run(canvas, request_data):
    """Submit one report run to a fresh JobRegistry, wait for it, and return (job, events)."""
    registry = JobRegistry()
    job = registry.submit(
        tool="gk_student_activity",
        work=lambda j: run_gk_student_activity(j, request_data, canvas=canvas),
    )
    events = [e async for e in job.stream()]
    await canvas.close()
    return job, events


class TestSpringTerms:
    def test_keeps_spring_terms_newest_first(self):
        """Only 'Spring' terms are kept (any case, whole word), dated ones newest first, undated last."""
        terms = [
            {"id": 1, "name": "Spring 2025", "start_at": "2025-01-10T00:00:00Z"},
            {"id": 2, "name": "Fall 2026", "start_at": "2026-08-20T00:00:00Z"},
            {"id": 3, "name": "SPRING 2027", "start_at": "2027-01-10T00:00:00Z"},
            {"id": 4, "name": "Spring 2026", "start_at": None},
            {"id": 5, "name": "Springfield Sandbox"},
            {"id": 6, "name": None},
        ]
        assert [t["id"] for t in spring_terms(terms)] == [3, 1, 4]


class TestResolveTerm:
    async def test_resolves_by_id_and_by_name(self):
        """A term resolves by numeric id or by name, ignoring case and spaces."""
        canvas = _canvas_with_handler(_pipeline_handler(terms=[{"id": 5, "name": "Spring 2027"}]))
        try:
            assert await resolve_term(canvas, account_id=1, term_id=5, term_name=None) == (5, "Spring 2027")
            assert await resolve_term(canvas, account_id=1, term_id=None, term_name=" spring 2027 ") == (5, "Spring 2027")
        finally:
            await canvas.close()

    async def test_unknown_or_ambiguous_raises(self):
        """An unknown id, an unknown name, or two same-named terms are errors."""
        canvas = _canvas_with_handler(_pipeline_handler(terms=[
            {"id": 1, "name": "Spring 2027"}, {"id": 2, "name": "spring 2027"},
        ]))
        try:
            with pytest.raises(TermResolutionError):
                await resolve_term(canvas, account_id=1, term_id=999, term_name=None)
            with pytest.raises(TermResolutionError, match="Closest matches"):
                await resolve_term(canvas, account_id=1, term_id=None, term_name="Spring")
            with pytest.raises(TermResolutionError, match=r"\[1, 2\]"):
                await resolve_term(canvas, account_id=1, term_id=None, term_name="Spring 2027")
            with pytest.raises(TermResolutionError):
                await resolve_term(canvas, account_id=1, term_id=None, term_name=None)
        finally:
            await canvas.close()


class TestRunGkStudentActivity:
    async def test_reports_only_students_with_no_activity(self):
        """Only GK courses are read, and only the never-active student makes the report."""
        seen: list[str] = []
        job, events = await _run(_canvas_with_handler(_pipeline_handler(seen=seen)), {"term_id": 1})

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["rows"] == [{
            "sortable_name": "Doe, Jane", "sis_user_id": "j1", "email": "j@x.com",
            "sis_course_id": "202710-THE-101-GK-A", "course_name": "Intro Theology",
            "mom_email": "", "dad_email": "", "guardian_email": "",
        }]
        stats = job.result["stats"]
        assert (stats["parent_file_loaded"], stats["parents_matched"], stats["parents_unmatched"]) == (False, 0, 1)
        assert stats["term_name"] == "Spring 2027"
        assert stats["search_term"] == "-GK"
        assert (stats["course_count"], stats["student_count"], stats["row_count"]) == (1, 2, 1)
        assert stats["failed_request_count"] == 0
        assert "/api/v1/courses/20/enrollments" not in seen
        assert "/api/v1/users/2" not in seen  # active students' profiles aren't fetched
        assert [e.type for e in events][0] == "start"
        assert [e.type for e in events][-1] == "result"

    async def test_stored_parent_file_fills_parent_emails(self):
        """With a parent file stored, a matched student's row carries their parents' emails."""
        parents.save(
            b"Email,FUS Email,Mom Email,Dad Email\n,J@X.com,mom@x.com,dad@x.com\n,other@x.com,a@x.com,\n",
            "parents.csv",
        )
        job, _ = await _run(_canvas_with_handler(_pipeline_handler()), {"term_id": 1})
        row = job.result["rows"][0]
        assert (row["mom_email"], row["dad_email"], row["guardian_email"]) == ("mom@x.com", "dad@x.com", "")
        stats = job.result["stats"]
        assert (stats["parent_file_loaded"], stats["parents_matched"], stats["parents_unmatched"]) == (True, 1, 0)

    async def test_custom_search_term(self):
        """A request search_term overrides the -GK default."""
        courses = [{"id": 10, "sis_course_id": "202710-THE-101-XX-A", "name": "X"}]
        job, _ = await _run(
            _canvas_with_handler(_pipeline_handler(courses=courses)), {"term_id": 1, "search_term": "-XX-"},
        )
        assert job.result["stats"]["course_count"] == 1
        assert job.result["stats"]["row_count"] == 1

    async def test_no_courses_warns_and_returns_empty(self):
        """With no GK courses in the term the run still succeeds, with a warning and no rows."""
        courses = [{"id": 20, "sis_course_id": "202710-THE-101-A", "name": "On campus"}]
        job, events = await _run(_canvas_with_handler(_pipeline_handler(courses=courses)), {"term_id": 1})
        assert job.status == JobStatus.SUCCEEDED
        assert job.result["rows"] == []
        assert job.result["stats"]["course_count"] == 0
        assert any(e.type == "warning" and "No courses" in e.data["message"] for e in events)

    async def test_everyone_active_skips_profile_lookups(self):
        """When every student has activity, no profiles are fetched and there are no rows."""
        seen: list[str] = []
        enrollments = {10: [{"user_id": 2, "course_id": 10, "enrollment_state": "active",
                             "last_activity_at": "2027-01-20T10:00:00Z"}]}
        job, _ = await _run(
            _canvas_with_handler(_pipeline_handler(enrollments=enrollments, seen=seen)), {"term_id": 1},
        )
        assert job.result["rows"] == []
        assert job.result["stats"]["student_count"] == 1
        assert not any("/users/" in p for p in seen)

    async def test_failed_course_is_reported_not_fatal(self):
        """A course whose enrollments fail is listed in courses_failed and a warning is emitted."""
        courses = [
            {"id": 10, "sis_course_id": "202710-THE-101-GK-A", "name": "Intro Theology"},
            {"id": 11, "sis_course_id": "202710-ENG-101-GK-A", "name": "Writing"},
        ]
        handler = _pipeline_handler(
            courses=courses, overrides={"/courses/11/enrollments": lambda r: httpx.Response(403, json={})},
        )
        job, events = await _run(_canvas_with_handler(handler), {"term_id": 1})

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["row_count"] == 1
        assert job.result["stats"]["failed_request_count"] == 1
        assert job.result["stats"]["failures_by_stage"] == {"enrollments": 1}
        assert job.result["stats"]["courses_failed"] == ["202710-ENG-101-GK-A"]
        assert any(e.type == "warning" and "1 Canvas request(s) failed" in e.data["message"] for e in events)

    async def test_unknown_term_fails_the_job(self):
        """A term that can't be resolved fails the whole job with the resolution message."""
        job, _ = await _run(_canvas_with_handler(_pipeline_handler()), {"term_id": 999})
        assert job.status == JobStatus.FAILED
        assert "999" in job.error
