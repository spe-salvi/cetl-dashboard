"""Unit tests for the readygo_feed orchestration function."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.readygo_feed.orchestration import PER_PAGE, run_readygo_feed


def _course(course_id, code, sis_id=None, teachers=1, students=0):
    """
    Build a minimal Canvas course payload; SIS id defaults to the code.
    Defaults to one teacher and no students so the course is kept.
    """
    return {
        "id": course_id,
        "course_code": code,
        "sis_course_id": sis_id or code,
        "teachers": [{"id": 900 + i} for i in range(teachers)],
        "total_students": students,
    }


def _mock_canvas(courses=None, enrollments=None, term_name="Fall 2026"):
    """
    An AsyncMock CanvasClient whose course listing returns `courses` and
    whose term lookup returns a term named `term_name`.

    The per-course enrollments check serves `enrollments[course_id]` (a list
    of enrollment dicts) when given; otherwise it serves one active
    enrollment per teacher and student in the course's listing payload.
    """
    canvas = AsyncMock()
    by_id = {c.get("id"): c for c in (courses or [])}
    overrides = enrollments or {}

    async def get_paginated_json(path, params=None):
        """Serve the course listing and enrollment checks; fail loudly on anything else."""
        if path.endswith("/courses"):
            return courses or []
        if path.endswith("/enrollments"):
            course_id = int(path.split("/")[-2])
            if course_id in overrides:
                return overrides[course_id]
            c = by_id[course_id]
            return (
                [_enrollment("TeacherEnrollment")] * len(c.get("teachers") or [])
                + [_enrollment("StudentEnrollment")] * (c.get("total_students") or 0)
            )
        raise AssertionError(f"unexpected path: {path}")

    async def get_json(path, params=None):
        """Serve the single-term lookup; fail loudly on anything else."""
        if "/terms/" in path:
            return {"id": int(path.split("/")[-1]), "name": term_name}
        raise AssertionError(f"unexpected path: {path}")

    canvas.get_paginated_json.side_effect = get_paginated_json
    canvas.get_json.side_effect = get_json
    canvas._cache = None
    canvas.http_client = object()
    return canvas


def _enrollment(kind, state="active"):
    """One Canvas enrollment row of type `kind` in `state`."""
    return {"type": kind, "enrollment_state": state}


async def _run(request_data, canvas):
    """Submit one orchestration run to a fresh registry and wait for it to finish."""
    registry = JobRegistry()
    job = registry.submit(
        tool="readygo_feed",
        work=lambda j: run_readygo_feed(j, request_data, canvas=canvas),
    )
    try:
        await job._task
    except Exception:
        pass
    return job


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Give every test a known account/base URL and no tool-level env overrides."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.test")
    monkeypatch.setenv("CANVAS_TOKEN", "tok")
    for key in ("READYGO_DEFAULT_TERM", "READYGO_SEARCH_TERM"):
        monkeypatch.delenv(key, raising=False)


class TestRunReadyGoFeed:
    async def test_missing_term_id_raises(self):
        """With no term in the request and no default configured, the job fails naming term_id."""
        registry = JobRegistry()
        canvas = _mock_canvas()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(j, {}, canvas=canvas),
        )
        await job._task
        assert job.error is not None
        assert "term_id" in job.error

    async def test_default_term_used_when_request_omits_it(self, monkeypatch):
        """READYGO_DEFAULT_TERM fills in a missing request term_id."""
        monkeypatch.setenv("READYGO_DEFAULT_TERM", "101")
        canvas = _mock_canvas(courses=[_course(1, "THE-501-OL-1A")])
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(j, {}, canvas=canvas),
        )
        await job._task
        assert job.error is None
        assert job.result["stats"]["term_id"] == 101

    async def test_successful_run_builds_fa_sp_segments(self):
        """A fall term returns the three fa-sp segments with their rows."""
        canvas = _mock_canvas(
            courses=[
                _course(1, "THE-501-OL-1A"),
                _course(2, "BUS-601-OL-2B"),
                _course(3, "THE-700-OL-3E"),
            ]
        )
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(
                j, {"term_id": 101}, canvas=canvas,
            ),
        )
        await job._task

        assert job.error is None
        labels = [s["label"] for s in job.result["segments"]]
        assert labels == ["grad_ol_one", "grad_ol_two", "ol_long"]
        grad_ol_one = next(s for s in job.result["segments"] if s["label"] == "grad_ol_one")
        assert grad_ol_one["count"] == 1
        assert grad_ol_one["rows"][0]["sisCourseIds"] == "THE-501-OL-1A"

    async def test_summer_term_produces_five_segments(self):
        """A term named Summer returns all five segments in order."""
        canvas = _mock_canvas(courses=[_course(1, "PHI-201-OL-1C")], term_name="Summer 2027")
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(
                j, {"term_id": 101}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["stats"]["semester_type"] == "summer"
        labels = [s["label"] for s in job.result["segments"]]
        assert labels == [
            "grad_ol_one", "grad_ol_two",
            "undergrad_ol_one", "undergrad_ol_two",
            "ol_long",
        ]

    async def test_uses_reference_query_params(self):
        """The course listing sends the reference tool's search/term/enrollment filters."""
        canvas = _mock_canvas(courses=[])
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(
                j, {"term_id": 101, "search_term": "-XY-"}, canvas=canvas,
            ),
        )
        await job._task
        _, kwargs = canvas.get_paginated_json.call_args
        params = kwargs["params"]
        assert params["search_term"] == "-XY-"
        assert params["enrollment_term_id"] == 101
        assert params["with_enrollments"] == "true"
        assert "include[]" not in params

    async def test_no_courses_emits_warning(self):
        """An empty course list still succeeds but emits a warning event."""
        canvas = _mock_canvas(courses=[])
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(j, {"term_id": 101}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        assert any(e.type == "warning" for e in events)

    async def test_progress_events_emitted(self):
        """The run reports progress ending at 100%."""
        canvas = _mock_canvas(courses=[_course(1, "THE-501-OL-1A")])
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(j, {"term_id": 101}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        progress = [e for e in events if e.type == "progress"]
        assert any(e.data.get("pct") == 100 for e in progress)

    async def test_stray_env_still_queries_the_injected_live_client(self):
        """An old request's env=beta is ignored: the run always uses the injected (live) client."""
        live_canvas = _mock_canvas(courses=[_course(1, "THE-501-OL-1A")])
        job = await _run({"term_id": 101, "env": "beta"}, live_canvas)
        assert job.status == JobStatus.SUCCEEDED
        live_canvas.get_paginated_json.assert_awaited()
        assert "env" not in job.result["stats"]


class TestCourseListingRequest:
    async def test_requests_max_page_size(self):
        """The course listing asks Canvas for 100 per page instead of its default 10."""
        canvas = _mock_canvas(courses=[])
        await _run({"term_id": 101}, canvas)
        _, kwargs = canvas.get_paginated_json.call_args
        assert kwargs["params"]["per_page"] == PER_PAGE == 100

    async def test_request_account_id_used_in_path(self):
        """A request account_id overrides CANVAS_ACCOUNT_ID in the listing path."""
        canvas = _mock_canvas(courses=[])
        await _run({"term_id": 101, "account_id": 55}, canvas)
        args, _ = canvas.get_paginated_json.call_args
        assert args[0] == "/api/v1/accounts/55/courses"

    async def test_default_account_id_used_when_omitted(self):
        """Without a request account_id the shared CANVAS_ACCOUNT_ID is used."""
        canvas = _mock_canvas(courses=[])
        await _run({"term_id": 101}, canvas)
        args, _ = canvas.get_paginated_json.call_args
        assert args[0] == "/api/v1/accounts/1/courses"

    async def test_env_default_used_for_search_term(self, monkeypatch):
        """READYGO_SEARCH_TERM applies when the request leaves the search term blank."""
        monkeypatch.setenv("READYGO_SEARCH_TERM", "-HY-")
        canvas = _mock_canvas(courses=[])
        await _run({"term_id": 101}, canvas)
        _, kwargs = canvas.get_paginated_json.call_args
        assert kwargs["params"]["search_term"] == "-HY-"

    async def test_paginates_with_original_filters_through_real_client(self):
        """
        Driven through the real CanvasClient: page 2 is requested with the
        original filters and per_page=100, not Canvas's broken Link.next.
        """
        seen: list[httpx.QueryParams] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Fake Canvas: page 1 links to a filter-less next URL; page 2 is the last."""
            if request.url.path.endswith("/enrollments"):
                return httpx.Response(200, json=[{"type": "StudentEnrollment", "enrollment_state": "active"}])
            if "/terms/" in request.url.path:
                return httpx.Response(200, json={"id": 101, "name": "Fall 2026"})
            seen.append(request.url.params)
            page = request.url.params.get("page")
            if page == "1":
                return httpx.Response(
                    200,
                    json=[_course(1, "THE-501-OL-1A")],
                    headers={"Link": '<https://canvas.test/api/v1/accounts/1/courses?page=2&per_page=10>; rel="next"'},
                )
            return httpx.Response(200, json=[_course(2, "BUS-601-OL-2B")])

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = CanvasClient(base_url="https://canvas.test", token="tok", http_client=http)
            job = await _run({"term_id": 101}, client)

        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["total_courses"] == 2
        assert [p.get("page") for p in seen] == ["1", "2"]
        for params in seen:
            assert params.get("per_page") == "100"
            assert params.get("search_term") == "-OL-"
            assert params.get("enrollment_term_id") == "101"


class TestCourseParsing:
    async def test_courses_without_id_are_skipped(self):
        """Payload entries with no id are dropped before segmenting."""
        canvas = _mock_canvas(courses=[{"course_code": "THE-501-OL-1A"}, _course(2, "BUS-601-OL-2B")])
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 1

    async def test_null_course_code_and_sis_id_do_not_crash(self):
        """Canvas nulls for course_code / sis_course_id are tolerated."""
        canvas = _mock_canvas(courses=[{
            "id": 1, "course_code": None, "sis_course_id": None,
            "teachers": [{"id": 9}], "total_students": None,
        }])
        job = await _run({"term_id": 101}, canvas)
        assert job.status == JobStatus.SUCCEEDED
        ol_long = next(s for s in job.result["segments"] if s["label"] == "ol_long")
        assert ol_long["rows"] == [{
            "sisCourseIds": "", "lmsCourseIds": "", "lmsUserIds": "",
            "sisUserIds": "", "customStartDate": "", "customEndDate": "",
        }]

    async def test_stats_shape(self):
        """The result stats echo the run inputs and per-segment counts."""
        canvas = _mock_canvas(courses=[_course(1, "THE-501-OL-1A")])
        job = await _run({"term_id": 101, "search_term": "-OL-"}, canvas)
        stats = job.result["stats"]
        assert stats == {
            "term_id": 101,
            "term_name": "Fall 2026",
            "semester_type": "fa-sp",
            "search_term": "-OL-",
            "total_courses": 1,
            "skipped_empty": 0,
            "segments": [
                {"label": "grad_ol_one", "count": 1},
                {"label": "grad_ol_two", "count": 0},
                {"label": "ol_long", "count": 0},
            ],
            "compared_with": None,
        }
        assert "metrics" in job.result


class TestEmptyCourses:
    async def test_course_with_no_people_is_left_out(self):
        """A course with no teacher and no student appears in no segment."""
        canvas = _mock_canvas(courses=[
            _course(1, "THE-501-OL-1A"),
            _course(2, "THE-502-OL-1A", teachers=0, students=0),
        ])
        job = await _run({"term_id": 101}, canvas)
        all_ids = [r["sisCourseIds"] for s in job.result["segments"] for r in s["rows"]]
        assert all_ids == ["THE-501-OL-1A"]
        assert job.result["stats"]["total_courses"] == 1
        assert job.result["stats"]["skipped_empty"] == 1

    async def test_teacher_with_zero_students_is_kept(self):
        """One teacher and zero students is enough to be reported."""
        canvas = _mock_canvas(courses=[_course(1, "THE-700-OL-3E", teachers=1, students=0)])
        job = await _run({"term_id": 101}, canvas)
        ol_long = next(s for s in job.result["segments"] if s["label"] == "ol_long")
        assert ol_long["count"] == 1

    async def test_students_without_teacher_are_kept(self):
        """Students alone (no teacher yet) also count as enrolled."""
        canvas = _mock_canvas(courses=[_course(1, "THE-700-OL-3E", teachers=0, students=4)])
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 1

    async def test_inactive_teacher_with_zero_students_is_left_out(self):
        """The listing shows a teacher, but their enrollment is inactive, so the course is skipped."""
        canvas = _mock_canvas(
            courses=[
                _course(1, "THE-726-OL-A", teachers=1, students=0),
                _course(2, "THE-700-OL-3E", teachers=1, students=0),
            ],
            enrollments={1: []},
        )
        job = await _run({"term_id": 101}, canvas)
        all_ids = [r["sisCourseIds"] for s in job.result["segments"] for r in s["rows"]]
        assert all_ids == ["THE-700-OL-3E"]
        assert job.result["stats"]["skipped_empty"] == 1

    async def test_listing_student_count_is_not_trusted(self):
        """A course the listing says has students is skipped when none are active."""
        canvas = _mock_canvas(
            courses=[_course(1, "THE-501-OL-1A", teachers=0, students=5)],
            enrollments={1: []},
        )
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 0
        assert job.result["stats"]["skipped_empty"] == 1

    @pytest.mark.parametrize("state", ["invited", "inactive", "completed", "rejected", "creation_pending"])
    async def test_non_active_enrollments_do_not_count(self, state):
        """Even if Canvas returned them, non-active teachers and students don't keep a course."""
        canvas = _mock_canvas(
            courses=[_course(1, "THE-501-OL-1A", teachers=1, students=1)],
            enrollments={1: [_enrollment("TeacherEnrollment", state), _enrollment("StudentEnrollment", state)]},
        )
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 0

    async def test_one_active_student_keeps_a_course(self):
        """An active student is enough, whatever state the other enrollments are in."""
        canvas = _mock_canvas(
            courses=[_course(1, "THE-501-OL-1A", teachers=1, students=2)],
            enrollments={1: [
                _enrollment("TeacherEnrollment", "inactive"),
                _enrollment("StudentEnrollment", "invited"),
                _enrollment("StudentEnrollment"),
            ]},
        )
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 1

    async def test_enrollment_check_asks_for_active_teachers_and_students(self):
        """Every course gets one enrollments call filtered to active teacher/student enrollments."""
        canvas = _mock_canvas(courses=[
            _course(7, "THE-700-OL-3E", teachers=1, students=0),
            _course(8, "THE-701-OL-3E", teachers=1, students=4),
        ])
        await _run({"term_id": 101}, canvas)
        calls = [c for c in canvas.get_paginated_json.call_args_list if c.args[0].endswith("/enrollments")]
        assert sorted(c.args[0] for c in calls) == [
            "/api/v1/courses/7/enrollments", "/api/v1/courses/8/enrollments",
        ]
        for c in calls:
            params = c.kwargs["params"]
            assert params["type[]"] == ["TeacherEnrollment", "StudentEnrollment"]
            assert params["state[]"] == ["active"]

    async def test_missing_people_fields_count_as_empty(self):
        """A payload without teachers/total_students is treated as empty."""
        canvas = _mock_canvas(courses=[{"id": 1, "course_code": "THE-501-OL-1A", "sis_course_id": "X"}])
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["total_courses"] == 0
        assert job.result["stats"]["skipped_empty"] == 1


class TestSemesterTypeFromTerm:
    async def test_term_looked_up_in_the_request_account(self):
        """The term is read from the same account the courses are listed in."""
        canvas = _mock_canvas(courses=[])
        await _run({"term_id": 101, "account_id": 55}, canvas)
        canvas.get_json.assert_awaited_once_with("/api/v1/accounts/55/terms/101")

    async def test_stray_semester_type_in_request_is_ignored(self):
        """An old client's semester_type can't override what the term name says."""
        canvas = _mock_canvas(courses=[], term_name="Spring 2027")
        job = await _run({"term_id": 101, "semester_type": "summer"}, canvas)
        assert job.result["stats"]["semester_type"] == "fa-sp"
        assert len(job.result["segments"]) == 3

    async def test_term_name_shown_in_start_message(self):
        """The start event names the term rather than its id."""
        canvas = _mock_canvas(courses=[], term_name="Summer 2027")
        registry = JobRegistry()
        job = registry.submit(
            tool="readygo_feed",
            work=lambda j: run_readygo_feed(j, {"term_id": 101}, canvas=canvas),
        )
        events = [e async for e in job.stream()]
        start = next(e for e in events if e.type == "start")
        assert "Summer 2027" in start.data["message"]

    async def test_unnamed_term_falls_back_to_fa_sp(self):
        """A term with no name gets the fall/spring segments."""
        canvas = _mock_canvas(courses=[], term_name=None)
        job = await _run({"term_id": 101}, canvas)
        assert job.result["stats"]["semester_type"] == "fa-sp"
        assert job.result["stats"]["term_name"] is None


def _segment(job, label):
    """One segment payload of a finished job's result."""
    return next(s for s in job.result["segments"] if s["label"] == label)


class TestComparisonWithPreviousRun:
    async def test_first_run_of_a_term_has_no_changes(self):
        """With no earlier run of the term, segments carry no changes and nothing is compared."""
        job = await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        assert job.result["stats"]["compared_with"] is None
        assert all("changes" not in s for s in job.result["segments"])

    async def test_second_run_lists_added_and_removed_courses(self):
        """A rerun of the same term lists what entered and left each segment."""
        first = await _run({"term_id": 101}, _mock_canvas(courses=[
            _course(1, "THE-501-OL-1A"), _course(2, "THE-502-OL-1A"),
        ]))
        second = await _run({"term_id": 101}, _mock_canvas(courses=[
            _course(2, "THE-502-OL-1A"), _course(3, "THE-503-OL-1A"),
        ]))

        assert second.result["stats"]["compared_with"] == {
            "run_at": first.created_at.isoformat(), "job_id": first.id,
        }
        changes = _segment(second, "grad_ol_one")["changes"]
        assert changes["added"] == 1 and changes["removed"] == 1
        assert changes["rows"] == [
            {"change": "added", "sisCourseIds": "THE-503-OL-1A", "courseCode": "THE-503-OL-1A", "canvasCourseId": 3},
            {"change": "removed", "sisCourseIds": "THE-501-OL-1A", "courseCode": "THE-501-OL-1A", "canvasCourseId": 1},
        ]
        # Unchanged segments still get an (empty) changes list.
        assert _segment(second, "ol_long")["changes"] == {"rows": [], "added": 0, "removed": 0}

    async def test_compares_with_the_most_recent_run_only(self):
        """The third run is compared with the second, not the first."""
        await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        second = await _run({"term_id": 101}, _mock_canvas(courses=[_course(2, "THE-502-OL-1A")]))
        third = await _run({"term_id": 101}, _mock_canvas(courses=[_course(2, "THE-502-OL-1A")]))
        assert third.result["stats"]["compared_with"]["job_id"] == second.id
        assert _segment(third, "grad_ol_one")["changes"]["rows"] == []

    async def test_other_terms_are_never_compared(self):
        """Fall 2026 is not compared with Summer 2026 or Fall 2025, only with Fall 2026."""
        await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")], term_name="Fall 2025"))
        await _run({"term_id": 102}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")], term_name="Summer 2026"))
        fall26 = await _run({"term_id": 103}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")], term_name="Fall 2026"))
        assert fall26.result["stats"]["compared_with"] is None

    async def test_different_search_term_is_not_compared(self):
        """A run with another search term matches other courses, so it isn't a baseline."""
        await _run({"term_id": 101, "search_term": "-OL-"}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        job = await _run({"term_id": 101, "search_term": "-HY-"}, _mock_canvas(courses=[]))
        assert job.result["stats"]["compared_with"] is None

    async def test_different_account_is_not_compared(self):
        """The same term id under another account is a separate history."""
        await _run({"term_id": 101, "account_id": 55}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        job = await _run({"term_id": 101}, _mock_canvas(courses=[]))
        assert job.result["stats"]["compared_with"] is None

    async def test_failed_run_is_not_saved(self):
        """A run that fails never becomes the baseline."""
        canvas = _mock_canvas(courses=[_course(1, "THE-501-OL-1A")])
        canvas.get_paginated_json.side_effect = RuntimeError("canvas down")
        failed = await _run({"term_id": 101}, canvas)
        assert failed.status == JobStatus.FAILED
        job = await _run({"term_id": 101}, _mock_canvas(courses=[]))
        assert job.result["stats"]["compared_with"] is None

    async def test_unreadable_history_is_ignored_and_replaced(self, run_history_dir):
        """A damaged saved run doesn't fail the next run; that run replaces it."""
        run_history_dir.mkdir(parents=True)
        (run_history_dir / "1-101-ol.json").write_text("{not json", encoding="utf-8")
        job = await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        assert job.status == JobStatus.SUCCEEDED
        assert job.result["stats"]["compared_with"] is None
        again = await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        assert again.result["stats"]["compared_with"]["job_id"] == job.id

    async def test_save_failure_does_not_fail_the_run(self, monkeypatch):
        """If the history can't be written, the run still succeeds with its files."""
        def refuse(_snapshot):
            raise OSError("disk full")
        monkeypatch.setattr("tools.readygo_feed.orchestration.history.save_run", refuse)
        job = await _run({"term_id": 101}, _mock_canvas(courses=[_course(1, "THE-501-OL-1A")]))
        assert job.status == JobStatus.SUCCEEDED


class TestCanvasFailures:
    async def test_canvas_403_fails_the_job_with_message(self):
        """A 403 on the course listing fails the whole run (there's nothing to segment)."""

        def handler(request: httpx.Request) -> httpx.Response:
            """Fake Canvas that refuses the listing."""
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = CanvasClient(base_url="https://canvas.test", token="tok", http_client=http)
            job = await _run({"term_id": 101}, client)

        assert job.status == JobStatus.FAILED
        assert job.error
