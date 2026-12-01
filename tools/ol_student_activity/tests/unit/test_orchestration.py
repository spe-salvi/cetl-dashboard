"""Unit tests for the ol_student_activity orchestration function (term resolution + full pipeline)."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.ol_student_activity.exceptions import TermResolutionError
from tools.ol_student_activity.orchestration import resolve_term, run_ol_student_activity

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
    monkeypatch.delenv("OL_ACTIVITY_FAILING_THRESHOLD", raising=False)
    monkeypatch.delenv("OL_ACTIVITY_SEARCH_TERM", raising=False)
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


def _full_pipeline_handler(*, term_id=1, term_name="Fall 2026", courses=None, terms=None, overrides=None):
    """
    A single handler covering every endpoint the pipeline touches: terms,
    account courses, per-course enrollments/assignment_groups/submissions/
    student_summaries, per-user profile, and per-enrollment activity.
    ``overrides`` maps a URL substring to a callable(request) that answers
    instead, for injecting failures into one endpoint/course.
    """
    courses = courses if courses is not None else [
        {"id": 10, "sis_course_id": "202530-THE-101-OL-A", "name": "Intro Theology"},
    ]
    terms = terms if terms is not None else [{"id": term_id, "name": term_name}]
    overrides = overrides or {}

    def handler(request):
        """Route one fake request to a canned Canvas response."""
        url = str(request.url)
        method = request.method

        for needle, responder in overrides.items():
            if needle in url:
                return responder(request)
        if url.endswith("/terms") or "/accounts/1/terms" in url:
            return httpx.Response(200, json=terms)
        if "/accounts/" in url and "/courses" in url:
            return httpx.Response(200, json=courses)
        if "/enrollments" in url:
            course_id = int(url.split("/courses/")[1].split("/")[0])
            return httpx.Response(200, json=[
                {"user_id": 1, "course_id": course_id, "enrollment_state": "active",
                 "grades": {"current_score": 45.0}},
            ])
        if "/assignment_groups" in url:
            return httpx.Response(200, json=[{
                "id": 1, "group_weight": 100,
                "assignments": [{"id": 100, "name": "HW1", "points_possible": 10}],
            }])
        if "/students/submissions" in url:
            return httpx.Response(200, json=[
                {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            ])
        if "/analytics/student_summaries" in url:
            return httpx.Response(200, json=[{"id": 1, "page_views": 12, "participations": 2}])
        if "/analytics/users/" in url:
            return httpx.Response(200, json={"page_views": {"2026-01-01": 1}, "participations": []})
        if url.rstrip("/").endswith("/users/1"):
            return httpx.Response(200, json={"id": 1, "sortable_name": "Doe, Jane", "sis_user_id": "j1", "email": "j@x.com"})
        raise AssertionError(f"unexpected request: {method} {url}")

    return handler


async def _run(canvas, request_data):
    """Submit one report run to a fresh JobRegistry, wait for it, and return (job, events)."""
    registry = JobRegistry()
    job = registry.submit(
        tool="ol_student_activity",
        work=lambda j: run_ol_student_activity(j, request_data, canvas=canvas),
    )
    events = [e async for e in job.stream()]
    return job, events


TWO_COURSES = [
    {"id": 10, "sis_course_id": "202530-THE-101-OL-A", "name": "Intro Theology"},
    {"id": 11, "sis_course_id": "202530-ENG-101-OL-B", "name": "Writing"},
]


class TestResolveTerm:
    async def test_resolves_by_id(self):
        """A numeric term id resolves to that term's id and name."""
        canvas = _canvas_with_handler(_full_pipeline_handler(term_id=5, term_name="Spring 2027"))
        try:
            term_id, term_name = await resolve_term(canvas, account_id=1, term_id=5, term_name=None)
            assert term_id == 5
            assert term_name == "Spring 2027"
        finally:
            await canvas.close()

    async def test_unknown_id_raises(self):
        """An id that isn't in the account's term list raises TermResolutionError."""
        canvas = _canvas_with_handler(_full_pipeline_handler(term_id=5))
        try:
            with pytest.raises(TermResolutionError):
                await resolve_term(canvas, account_id=1, term_id=999, term_name=None)
        finally:
            await canvas.close()

    async def test_resolves_by_exact_name(self):
        """An exact term name resolves to its id."""
        canvas = _canvas_with_handler(_full_pipeline_handler(term_id=5, term_name="Spring 2027"))
        try:
            term_id, term_name = await resolve_term(canvas, account_id=1, term_id=None, term_name="Spring 2027")
            assert term_id == 5
        finally:
            await canvas.close()

    async def test_name_match_ignores_case_and_whitespace(self):
        """'  spring 2027 ' still matches 'Spring 2027'."""
        canvas = _canvas_with_handler(_full_pipeline_handler(term_id=5, term_name="Spring 2027"))
        try:
            term_id, _ = await resolve_term(canvas, account_id=1, term_id=None, term_name="  spring 2027 ")
            assert term_id == 5
        finally:
            await canvas.close()

    async def test_unknown_name_suggests_close_matches(self):
        """A partial name raises with the containing term names as a hint."""
        canvas = _canvas_with_handler(_full_pipeline_handler(terms=[
            {"id": 1, "name": "Fall 2026"}, {"id": 2, "name": "Fall 2026 Intersession"},
        ]))
        try:
            with pytest.raises(TermResolutionError, match="Closest matches"):
                await resolve_term(canvas, account_id=1, term_id=None, term_name="Fall")
        finally:
            await canvas.close()

    async def test_ambiguous_name_raises(self):
        """Two terms with the same name are an error, listing both ids."""
        canvas = _canvas_with_handler(_full_pipeline_handler(terms=[
            {"id": 1, "name": "Fall 2026"}, {"id": 2, "name": "fall 2026"},
        ]))
        try:
            with pytest.raises(TermResolutionError, match=r"\[1, 2\]"):
                await resolve_term(canvas, account_id=1, term_id=None, term_name="Fall 2026")
        finally:
            await canvas.close()

    async def test_neither_provided_raises(self):
        """With no id and no name there is nothing to resolve."""
        canvas = _canvas_with_handler(_full_pipeline_handler())
        try:
            with pytest.raises(TermResolutionError):
                await resolve_term(canvas, account_id=1, term_id=None, term_name=None)
        finally:
            await canvas.close()


class TestRunOlStudentActivity:
    async def test_full_run_produces_expected_row(self):
        """A one-course undergrad run produces one merged, level-tagged row and matching stats."""
        canvas = _canvas_with_handler(_full_pipeline_handler())
        job, _ = await _run(canvas, {"term_id": 1, "level": "undergrad"})

        rows = job.result["rows"]
        assert len(rows) == 1
        row = rows[0]
        assert row["sortable_name"] == "Doe, Jane"
        assert row["current_score"] == 45.0
        assert row["failing"] is True
        assert row["missing"] == 1
        assert row["page_views"] == 12
        assert row["level"] == "undergrad"
        assert job.result["stats"]["term_name"] == "Fall 2026"
        assert job.result["stats"]["counts_by_level"] == {"undergrad": 1}
        assert job.result["stats"]["failing_count"] == 1
        assert job.result["stats"]["failed_request_count"] == 0
        assert job.result["stats"]["courses_failed"] == []

    async def test_emits_start_then_progress_then_result(self):
        """The stream starts with 'start', reports progress, and ends with 'result'."""
        canvas = _canvas_with_handler(_full_pipeline_handler())
        _, events = await _run(canvas, {"term_id": 1, "level": "undergrad"})
        types = [e.type for e in events]
        assert types[0] == "start"
        assert types.count("progress") >= 4
        assert types[-1] == "result"
        assert "warning" not in types

    async def test_both_levels_requested_grad_empty(self):
        """level='both' with only an undergrad course present should still succeed, with an
        empty grad bucket rather than raising."""
        canvas = _canvas_with_handler(_full_pipeline_handler())
        job, _ = await _run(canvas, {"term_id": 1, "level": "both"})

        assert job.result["stats"]["counts_by_level"] == {"undergrad": 1, "grad": 0}
        assert len(job.result["rows"]) == 1

    async def test_grad_only_tags_rows_grad(self):
        """level='grad' reports 500+ courses and tags their rows 'grad'."""
        canvas = _canvas_with_handler(_full_pipeline_handler(courses=[
            {"id": 10, "sis_course_id": "202530-THE-601-OL-A", "name": "Grad Seminar"},
        ]))
        job, _ = await _run(canvas, {"term_id": 1, "level": "grad"})
        assert [r["level"] for r in job.result["rows"]] == ["grad"]
        assert job.result["stats"]["counts_by_level"] == {"grad": 1}

    async def test_no_matching_courses_returns_empty_and_warns(self):
        """No online courses in the term gives zero rows plus a warning event."""
        canvas = _canvas_with_handler(_full_pipeline_handler(courses=[]))
        job, events = await _run(canvas, {"term_id": 1, "level": "undergrad"})

        assert job.result["rows"] == []
        assert any(e.type == "warning" for e in events)

    async def test_bad_term_id_fails_job_not_raises_to_caller(self):
        """An unresolvable term marks the job FAILED with the id in the message."""
        canvas = _canvas_with_handler(_full_pipeline_handler(term_id=1))
        job, _ = await _run(canvas, {"term_id": 999, "level": "undergrad"})

        assert job.status == JobStatus.FAILED
        assert job.error is not None
        assert "999" in job.error

    async def test_one_course_enrollment_error_reported_not_fatal(self):
        """Regression: a Canvas error on one course's enrollments used to fail the whole job.
        Now the other course's rows are kept and the failed course is named in stats."""
        canvas = _canvas_with_handler(_full_pipeline_handler(
            courses=TWO_COURSES,
            overrides={"/courses/11/enrollments": lambda r: httpx.Response(403, text="forbidden")},
        ))
        job, events = await _run(canvas, {"term_id": 1, "level": "undergrad"})

        assert job.status == JobStatus.SUCCEEDED
        assert [r["sis_course_id"] for r in job.result["rows"]] == ["202530-THE-101-OL-A"]
        stats = job.result["stats"]
        assert stats["courses_failed"] == ["202530-ENG-101-OL-B"]
        assert stats["failed_request_count"] == 1
        assert stats["failures_by_stage"] == {"enrollments": 1}
        warnings = [e for e in events if e.type == "warning"]
        assert len(warnings) == 1
        assert "1 Canvas request(s) failed" in warnings[0].data["message"]

    async def test_network_error_on_submissions_reported_not_fatal(self):
        """A network failure on one course's submissions keeps its rows (with zero counts) and is counted."""
        def drop(request):
            raise httpx.ConnectError("connection reset")

        canvas = _canvas_with_handler(_full_pipeline_handler(
            courses=TWO_COURSES, overrides={"/courses/11/students/submissions": drop},
        ))
        job, _ = await _run(canvas, {"term_id": 1, "level": "undergrad"})

        assert job.status == JobStatus.SUCCEEDED
        rows = {r["sis_course_id"]: r for r in job.result["rows"]}
        assert rows["202530-THE-101-OL-A"]["missing"] == 1
        assert rows["202530-ENG-101-OL-B"]["missing"] == 0
        assert job.result["stats"]["failures_by_stage"] == {"submissions": 1}
        assert job.result["stats"]["courses_failed"] == []

    async def test_failing_threshold_zero_is_honored(self):
        """Regression: failing_threshold=0 used to fall back to the 60 default via `or`."""
        canvas = _canvas_with_handler(_full_pipeline_handler())
        job, _ = await _run(canvas, {"term_id": 1, "level": "undergrad", "failing_threshold": 0})
        assert job.result["stats"]["failing_threshold"] == 0
        assert job.result["rows"][0]["failing"] is False

    async def test_threshold_and_search_term_defaults_from_settings(self, monkeypatch):
        """Unset request fields fall back to the OL_ACTIVITY_* env vars."""
        monkeypatch.setenv("OL_ACTIVITY_FAILING_THRESHOLD", "40")
        monkeypatch.setenv("OL_ACTIVITY_SEARCH_TERM", "-THE-")
        canvas = _canvas_with_handler(_full_pipeline_handler())
        job, _ = await _run(canvas, {"term_id": 1, "level": "undergrad"})
        stats = job.result["stats"]
        assert (stats["failing_threshold"], stats["search_term"]) == (40.0, "-THE-")
        assert job.result["rows"][0]["failing"] is False

    async def test_account_id_override_used_for_canvas_calls(self):
        """A request account_id replaces CANVAS_ACCOUNT_ID in the terms/courses URLs."""
        seen: list[str] = []
        inner = _full_pipeline_handler(terms=[{"id": 1, "name": "Fall 2026"}])

        def handler(request):
            """Record account-level URLs, answering as account 1 would."""
            url = str(request.url)
            if "/accounts/" in url:
                seen.append(request.url.path)
                url = url.replace("/accounts/77/", "/accounts/1/")
                return inner(httpx.Request(request.method, url))
            return inner(request)

        canvas = _canvas_with_handler(handler)
        job, _ = await _run(canvas, {"term_id": 1, "level": "undergrad", "account_id": 77})
        assert job.status == JobStatus.SUCCEEDED
        assert seen and all(p.startswith("/api/v1/accounts/77/") for p in seen)

