"""Unit tests for ol_student_activity service functions (Canvas fetches, submission math, merge)."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.ol_student_activity.models import (
    Activity, Course, Enrollment, Student, SubmissionStats, Summary,
)
from tools.ol_student_activity.service import (
    _to_number,
    compute_submission_stats,
    fetch_all_activity,
    fetch_all_enrollments,
    fetch_all_students,
    fetch_all_summaries,
    fetch_courses,
    fetch_filtered_submission_stats,
    fetch_valid_assignment_ids,
    merge_and_clean,
)

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


@pytest.fixture(autouse=True)
def no_retry_sleep(monkeypatch):
    """Make the shared retry decorator's backoff sleep zero seconds so 5xx/network tests run fast."""
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


def _client_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP calls are answered by ``handler`` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _course(cid="10", sis="202530-THE-101-OL-A", name="X") -> Course:
    """Shorthand for a Course model."""
    return Course(course_id=cid, sis_course_id=sis, course_name=name)


# ---------------------------------------------------------------------------
# fetch_courses — local level + search_term filtering
# ---------------------------------------------------------------------------

class TestFetchCourses:
    async def test_filters_by_level_and_search_term(self):
        """Only online (search_term) courses of the requested level are kept."""
        def handler(request):
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202530-THE-101-OL-A", "name": "Online UG"},
                {"id": 2, "sis_course_id": "202530-THE-101-A", "name": "On-ground UG"},
                {"id": 3, "sis_course_id": "202530-THE-501-OL-A", "name": "Online Grad"},
            ])

        canvas = _client_with_handler(handler)
        try:
            courses = await fetch_courses(
                canvas, account_id=1, term_id=42, level="undergrad", search_term="-OL-",
            )
            assert len(courses) == 1
            assert courses[0].course_id == "1"
        finally:
            await canvas.close()

    async def test_grad_level_returns_only_grad_courses(self):
        """level='grad' keeps 500+ course numbers only."""
        def handler(request):
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202530-THE-101-OL-A", "name": "Online UG"},
                {"id": 3, "sis_course_id": "202530-THE-501-OL-A", "name": "Online Grad"},
            ])

        canvas = _client_with_handler(handler)
        try:
            courses = await fetch_courses(canvas, account_id=1, term_id=42, level="grad", search_term="-OL-")
            assert [c.course_id for c in courses] == ["3"]
        finally:
            await canvas.close()

    async def test_course_without_sis_id_excluded(self):
        """A course with no SIS id can't match the online marker, so it's dropped."""
        def handler(request):
            return httpx.Response(200, json=[{"id": 1, "sis_course_id": None, "name": "Sandbox"}])

        canvas = _client_with_handler(handler)
        try:
            assert await fetch_courses(canvas, account_id=1, term_id=42, level="undergrad", search_term="-OL-") == []
        finally:
            await canvas.close()

    async def test_does_not_pass_canvas_search_term_param(self):
        """We filter locally — never send search_term to Canvas (its pagination on
        large search_term matches has been observed broken at this institution)."""
        seen_params = {}

        def handler(request):
            seen_params.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        try:
            await fetch_courses(canvas, account_id=1, term_id=42, level="undergrad", search_term="-OL-")
            assert "search_term" not in seen_params
            assert seen_params.get("enrollment_term_id") == "42"
        finally:
            await canvas.close()

    async def test_account_error_propagates(self):
        """The account-wide course list is not a per-item fetch: a 403 there fails the run."""
        from elearning_shared.exceptions import CanvasApiError

        def handler(request):
            return httpx.Response(403, text="forbidden")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError):
                await fetch_courses(canvas, account_id=1, term_id=42, level="undergrad", search_term="-OL-")
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# fetch_all_enrollments — drops inactive, tolerates one bad course
# ---------------------------------------------------------------------------

class TestFetchAllEnrollments:
    async def test_drops_inactive_and_flattens(self):
        """Inactive (SIS-deactivated) enrollments are filtered out."""
        def handler(request):
            return httpx.Response(200, json=[
                {"user_id": 1, "course_id": 10, "enrollment_state": "active", "grades": {}},
                {"user_id": 2, "course_id": 10, "enrollment_state": "inactive", "grades": {}},
            ])

        canvas = _client_with_handler(handler)
        courses = [_course()]
        try:
            enrollments = await fetch_all_enrollments(canvas, courses, concurrency=5)
            assert len(enrollments) == 1
            assert enrollments[0].user_id == "1"
        finally:
            await canvas.close()

    async def test_one_course_error_does_not_fail_others(self):
        """Regression: a Canvas error on one course used to raise and fail the whole job."""
        def handler(request):
            if "/courses/11/" in str(request.url):
                return httpx.Response(403, text="forbidden")
            return httpx.Response(200, json=[
                {"user_id": 1, "course_id": 10, "enrollment_state": "active", "grades": {}},
            ])

        canvas = _client_with_handler(handler)
        courses = [_course("10"), _course("11", sis="202530-ENG-101-OL-B")]
        failures: list[dict] = []
        try:
            enrollments = await fetch_all_enrollments(canvas, courses, concurrency=5, failures=failures)
            assert [e.course_id for e in enrollments] == ["10"]
            assert len(failures) == 1
            assert failures[0]["stage"] == "enrollments"
            assert failures[0]["sis_course_id"] == "202530-ENG-101-OL-B"
            assert failures[0]["course_id"] == "11"
        finally:
            await canvas.close()

    async def test_network_error_recorded_not_raised(self):
        """An httpx.TransportError (after retries) is recorded as a failure, not raised."""
        def handler(request):
            raise httpx.ConnectError("connection refused")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            enrollments = await fetch_all_enrollments(canvas, [_course()], concurrency=5, failures=failures)
            assert enrollments == []
            assert failures[0]["stage"] == "enrollments"
            assert "connection refused" in failures[0]["error"]
        finally:
            await canvas.close()

    async def test_failure_without_collector_is_still_swallowed(self):
        """Callers that don't pass a failures list still get a non-raising fetch."""
        def handler(request):
            return httpx.Response(404, text="gone")

        canvas = _client_with_handler(handler)
        try:
            assert await fetch_all_enrollments(canvas, [_course()], concurrency=5) == []
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# fetch_valid_assignment_ids — 404/error tolerance
# ---------------------------------------------------------------------------

class TestFetchValidAssignmentIds:
    async def test_error_falls_back_to_empty(self):
        """A 5xx (after retries) gives the course an empty id set and name map."""
        def handler(request):
            return httpx.Response(500, text="boom")

        canvas = _client_with_handler(handler)
        courses = [_course()]
        failures: list[dict] = []
        try:
            valid_ids, names = await fetch_valid_assignment_ids(canvas, courses, concurrency=5, failures=failures)
            assert valid_ids["10"] == set()
            assert names["10"] == {}
            assert [f["stage"] for f in failures] == ["assignment_groups"]
        finally:
            await canvas.close()

    async def test_computes_valid_ids_and_names(self):
        """Gradable assignments are returned with an id->name map."""
        def handler(request):
            return httpx.Response(200, json=[{
                "id": 1, "group_weight": 10,
                "assignments": [{"id": 100, "name": "HW1", "points_possible": 10}],
            }])

        canvas = _client_with_handler(handler)
        courses = [_course()]
        try:
            valid_ids, names = await fetch_valid_assignment_ids(canvas, courses, concurrency=5)
            assert valid_ids["10"] == {"100"}
            assert names["10"] == {"100": "HW1"}
        finally:
            await canvas.close()

    async def test_names_include_non_gradable_and_fallback_label(self):
        """Names cover every assignment (even zero-point ones); a nameless one is labelled 'id=<id>'."""
        def handler(request):
            return httpx.Response(200, json=[{
                "id": 1, "group_weight": 10,
                "assignments": [{"id": 100, "points_possible": 0}, {"id": 101, "name": "Quiz", "points_possible": 5}],
            }])

        canvas = _client_with_handler(handler)
        try:
            valid_ids, names = await fetch_valid_assignment_ids(canvas, [_course()], concurrency=5)
            assert valid_ids["10"] == {"101"}
            assert names["10"] == {"100": "id=100", "101": "Quiz"}
        finally:
            await canvas.close()

    async def test_network_error_recorded(self):
        """A network failure on one course is recorded and doesn't raise."""
        def handler(request):
            raise httpx.ReadTimeout("timed out")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            valid_ids, _ = await fetch_valid_assignment_ids(canvas, [_course()], concurrency=5, failures=failures)
            assert valid_ids["10"] == set()
            assert failures[0]["stage"] == "assignment_groups"
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# compute_submission_stats — universal-exclusion + per-student counts
# ---------------------------------------------------------------------------

class TestComputeSubmissionStats:
    def test_empty_grouped_submissions_returns_empty_stats_per_user(self):
        """No submission data gives every enrolled student zero counts."""
        stats, excluded = compute_submission_stats("10", [], {"100"}, {"1", "2"})
        assert {s.user_id for s in stats} == {"1", "2"}
        assert all(s.missing == 0 and s.late == 0 for s in stats)
        assert excluded == set()

    def test_universal_missing_assignment_excluded(self):
        """An assignment every enrolled student is missing is excluded and not counted."""
        grouped = [
            {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 2, "submissions": [{"assignment_id": 100, "missing": True}]},
        ]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2"})
        assert excluded == {"100"}
        assert all(s.missing == 0 for s in stats)

    def test_universal_mix_of_missing_and_late_excluded(self):
        """'Everyone missing OR late' also triggers the exclusion."""
        grouped = [
            {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 2, "submissions": [{"assignment_id": 100, "late": True}]},
        ]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2"})
        assert excluded == {"100"}
        assert all(s.missing == 0 and s.late == 0 for s in stats)

    def test_partial_missing_not_excluded(self):
        """If only some students missed it, it counts normally."""
        grouped = [
            {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 2, "submissions": [{"assignment_id": 100, "missing": False}]},
        ]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2"})
        assert excluded == set()
        by_user = {s.user_id: s for s in stats}
        assert by_user["1"].missing == 1
        assert by_user["2"].missing == 0

    def test_not_excluded_when_some_students_have_no_submission_record(self):
        """Fewer submission records than enrolled students means not everyone missed it."""
        grouped = [
            {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 2, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 3, "submissions": []},
        ]
        _, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2", "3"})
        assert excluded == set()

    def test_inactive_student_submissions_ignored_for_exclusion(self):
        """Regression: a dropped (non-enrolled) student's on-time submission no longer blocks the
        'every enrolled student missed it' exclusion."""
        grouped = [
            {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 2, "submissions": [{"assignment_id": 100, "missing": True}]},
            {"user_id": 99, "submissions": [{"assignment_id": 100, "missing": False}]},
        ]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2"})
        assert excluded == {"100"}
        assert {s.user_id for s in stats} == {"1", "2"}

    def test_late_counted_separately_from_missing(self):
        """Missing and late are tallied independently per student."""
        grouped = [
            {"user_id": 1, "submissions": [
                {"assignment_id": 100, "missing": True},
                {"assignment_id": 101, "late": True},
                {"assignment_id": 102, "late": True},
            ]},
            {"user_id": 2, "submissions": []},
        ]
        stats, _ = compute_submission_stats("10", grouped, {"100", "101", "102"}, {"1", "2"})
        s1 = next(s for s in stats if s.user_id == "1")
        assert (s1.missing, s1.late) == (1, 2)

    def test_single_student_course_never_universally_excludes(self):
        """total <= 1 skips the universal-exclusion check entirely (matches the reference)."""
        grouped = [{"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]}]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1"})
        assert excluded == set()
        assert stats[0].missing == 1

    def test_ids_outside_valid_set_ignored(self):
        """Missing marks on non-gradable assignments don't count."""
        grouped = [{"user_id": 1, "submissions": [{"assignment_id": 999, "missing": True}]}]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1"})
        assert stats[0].missing == 0

    def test_enrolled_user_missing_from_response_gets_empty_stats(self):
        """An enrolled student absent from Canvas's response still gets a zero row."""
        grouped = [{"user_id": 1, "submissions": []}]
        stats, excluded = compute_submission_stats("10", grouped, {"100"}, {"1", "2"})
        by_user = {s.user_id: s for s in stats}
        assert by_user["2"].missing == 0
        assert by_user["2"].late == 0


class TestFetchFilteredSubmissionStats:
    async def test_error_falls_back_to_empty_stats(self):
        """A failed submissions call gives every enrolled student zeros and is recorded."""
        def handler(request):
            return httpx.Response(500, text="boom")

        canvas = _client_with_handler(handler)
        courses = [_course()]
        failures: list[dict] = []
        try:
            stats, exclusions = await fetch_filtered_submission_stats(
                canvas, courses, {"10": {"100"}}, {"10": {}}, {"10": {"1", "2"}},
                concurrency=5, failures=failures,
            )
            assert {s.user_id for s in stats} == {"1", "2"}
            assert exclusions == []
            assert [f["stage"] for f in failures] == ["submissions"]
        finally:
            await canvas.close()

    async def test_network_error_falls_back_to_empty_stats(self):
        """Regression: an httpx.TransportError used to escape and fail the whole job."""
        def handler(request):
            raise httpx.ConnectError("reset")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            stats, _ = await fetch_filtered_submission_stats(
                canvas, [_course()], {"10": {"100"}}, {"10": {}}, {"10": {"1"}},
                concurrency=5, failures=failures,
            )
            assert [s.user_id for s in stats] == ["1"]
            assert failures[0]["stage"] == "submissions"
        finally:
            await canvas.close()

    async def test_exclusion_rows_carry_course_and_assignment_name(self):
        """Universally-missed assignments come back as FilteredAssignments rows with names and counts."""
        def handler(request):
            return httpx.Response(200, json=[
                {"user_id": 1, "submissions": [{"assignment_id": 100, "missing": True}]},
                {"user_id": 2, "submissions": [{"assignment_id": 100, "missing": True}]},
            ])

        canvas = _client_with_handler(handler)
        course = _course(name="Intro Theology")
        try:
            _, exclusions = await fetch_filtered_submission_stats(
                canvas, [course], {"10": {"100"}}, {"10": {"100": "Syllabus Quiz"}}, {"10": {"1", "2"}},
                concurrency=5,
            )
            assert exclusions == [{
                "sis_course_id": "202530-THE-101-OL-A", "course_name": "Intro Theology",
                "assignment_name": "Syllabus Quiz", "total_students": 2,
            }]
        finally:
            await canvas.close()

    async def test_exclusion_row_uses_id_label_when_name_unknown(self):
        """If the assignment's name wasn't fetched, the row shows 'id=<id>'."""
        def handler(request):
            return httpx.Response(200, json=[
                {"user_id": 1, "submissions": [{"assignment_id": 100, "late": True}]},
                {"user_id": 2, "submissions": [{"assignment_id": 100, "late": True}]},
            ])

        canvas = _client_with_handler(handler)
        try:
            _, exclusions = await fetch_filtered_submission_stats(
                canvas, [_course()], {"10": {"100"}}, {}, {"10": {"1", "2"}}, concurrency=5,
            )
            assert exclusions[0]["assignment_name"] == "id=100"
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# fetch_all_summaries — 404 quiet, error recorded but non-fatal
# ---------------------------------------------------------------------------

class TestFetchAllSummaries:
    async def test_404_yields_empty_list(self):
        """No analytics for a course (404) is normal: empty result, not a failure."""
        def handler(request):
            return httpx.Response(404, text="not found")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            summaries = await fetch_all_summaries(canvas, [_course()], concurrency=5, failures=failures)
            assert summaries == []
            assert failures == []
        finally:
            await canvas.close()

    async def test_non_404_error_recorded(self):
        """A 403 on summaries is recorded as a failure and yields no summaries."""
        def handler(request):
            return httpx.Response(403, text="forbidden")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            assert await fetch_all_summaries(canvas, [_course()], concurrency=5, failures=failures) == []
            assert failures[0]["stage"] == "summaries"
        finally:
            await canvas.close()

    async def test_parses_page_views_per_student(self):
        """Successful summaries are parsed per student and tagged with the course id."""
        def handler(request):
            return httpx.Response(200, json=[{"id": 1, "page_views": 7, "participations": 2}])

        canvas = _client_with_handler(handler)
        try:
            summaries = await fetch_all_summaries(canvas, [_course()], concurrency=5)
            assert (summaries[0].user_id, summaries[0].course_id, summaries[0].page_views) == ("1", "10", 7)
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# fetch_all_students — failures dropped, not raised
# ---------------------------------------------------------------------------

class TestFetchAllStudents:
    async def test_failed_fetch_dropped(self):
        """A student whose profile 404s is dropped and recorded."""
        def handler(request):
            return httpx.Response(404, text="not found")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            students = await fetch_all_students(canvas, ["1"], concurrency=5, failures=failures)
            assert students == []
            assert failures == [{
                "stage": "students", "course_id": None, "sis_course_id": None,
                "user_id": "1", "error": failures[0]["error"],
            }]
        finally:
            await canvas.close()

    async def test_network_error_dropped(self):
        """A network failure on one profile drops just that student."""
        def handler(request):
            if request.url.path.endswith("/users/2"):
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json={"id": 1, "sortable_name": "Doe, J"})

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            students = await fetch_all_students(canvas, ["1", "2"], concurrency=5, failures=failures)
            assert [s.user_id for s in students] == ["1"]
            assert failures[0]["user_id"] == "2"
        finally:
            await canvas.close()

    async def test_successful_fetch_parsed(self):
        """A profile response becomes a Student with name, SIS id and email."""
        def handler(request):
            return httpx.Response(200, json={"id": 1, "sortable_name": "Doe, J", "sis_user_id": "j1", "email": "j@x.com"})

        canvas = _client_with_handler(handler)
        try:
            students = await fetch_all_students(canvas, ["1"], concurrency=5)
            assert students[0].sortable_name == "Doe, J"
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# fetch_all_activity — 404 falls back to empty
# ---------------------------------------------------------------------------

class TestFetchAllActivity:
    _enrollment = Enrollment(user_id="1", course_id="10", current_score=None, enrollment_state="active")

    async def test_404_falls_back_to_empty_activity(self):
        """No activity recorded (404) gives an empty Activity and no failure."""
        def handler(request):
            return httpx.Response(404, text="not found")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            activities = await fetch_all_activity(canvas, [self._enrollment], concurrency=5, failures=failures)
            assert activities[0].last_pageview is None
            assert failures == []
        finally:
            await canvas.close()

    async def test_other_error_falls_back_and_is_recorded(self):
        """A network error gives an empty Activity and a failure naming the student and course."""
        def handler(request):
            raise httpx.ConnectError("refused")

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            activities = await fetch_all_activity(canvas, [self._enrollment], concurrency=5, failures=failures)
            assert activities[0].last_participation is None
            assert (failures[0]["stage"], failures[0]["user_id"], failures[0]["course_id"]) == ("activity", "1", "10")
        finally:
            await canvas.close()

    async def test_parses_latest_timestamps(self):
        """A successful response is parsed into last page view / participation."""
        def handler(request):
            return httpx.Response(200, json={
                "page_views": {"2026-01-01T10:00:00Z": 1, "2026-02-01T10:00:00Z": 3},
                "participations": [{"created_at": "2026-01-15T00:00:00Z"}],
            })

        canvas = _client_with_handler(handler)
        try:
            [activity] = await fetch_all_activity(canvas, [self._enrollment], concurrency=5)
            assert activity.last_pageview == "2026-02-01T10:00:00Z"
            assert activity.last_participation == "2026-01-15T00:00:00Z"
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# merge_and_clean — exclusion rules + failing threshold
# ---------------------------------------------------------------------------

class TestMergeAndClean:
    def _base_args(self, **overrides):
        """Arguments for one fully-populated student in one course, with optional overrides."""
        args = dict(
            courses=[Course(course_id="10", sis_course_id="202530-THE-101-OL-A", course_name="Intro")],
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=50.0, enrollment_state="active")],
            submission_stats=[SubmissionStats(user_id="1", course_id="10", missing=2, late=1)],
            summaries=[Summary(user_id="1", course_id="10", missing=0, late=0, page_views=5, participations=3)],
            students=[Student(user_id="1", sortable_name="Doe, Jane", sis_user_id="j1", email="j@x.com")],
            activities=[Activity(user_id="1", course_id="10", last_pageview="2026-01-01", last_participation=None)],
            failing_threshold=60.0,
        )
        args.update(overrides)
        return args

    def test_basic_merge_produces_one_row(self):
        """One enrollment with all data joined gives one complete row."""
        rows = merge_and_clean(**self._base_args())
        assert len(rows) == 1
        row = rows[0]
        assert row["sortable_name"] == "Doe, Jane"
        assert row["current_score"] == 50.0
        assert row["missing"] == 2
        assert row["page_views"] == 5

    def test_row_has_exactly_the_final_columns(self):
        """Merged rows carry the documented column set (level is added later by orchestration)."""
        from tools.ol_student_activity.service import FINAL_COLUMNS
        assert list(merge_and_clean(**self._base_args())[0].keys()) == FINAL_COLUMNS

    def test_failing_flag_true_below_threshold(self):
        """A score between 0 and the threshold is flagged failing."""
        rows = merge_and_clean(**self._base_args())
        assert rows[0]["failing"] is True

    def test_score_equal_to_threshold_not_failing(self):
        """The threshold is exclusive: exactly 60 with a 60 threshold is passing."""
        args = self._base_args(
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=60.0, enrollment_state="active")],
        )
        assert merge_and_clean(**args)[0]["failing"] is False

    def test_custom_threshold_respected(self):
        """A higher threshold flags a score that would pass at 60."""
        args = self._base_args(
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=65.0, enrollment_state="active")],
            failing_threshold=70.0,
        )
        assert merge_and_clean(**args)[0]["failing"] is True

    def test_exact_zero_score_not_failing(self):
        """A literal 0 is treated as 'no grades yet', not failing."""
        args = self._base_args(
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=0, enrollment_state="active")],
        )
        rows = merge_and_clean(**args)
        assert rows[0]["current_score"] == 0.0
        assert rows[0]["failing"] is False

    def test_score_above_threshold_not_failing(self):
        """A passing score isn't flagged."""
        args = self._base_args(
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=95.0, enrollment_state="active")],
        )
        rows = merge_and_clean(**args)
        assert rows[0]["failing"] is False

    def test_none_score_treated_as_zero_not_failing(self):
        """No current score becomes 0.0 and isn't flagged."""
        args = self._base_args(
            enrollments=[Enrollment(user_id="1", course_id="10", current_score=None, enrollment_state="active")],
        )
        rows = merge_and_clean(**args)
        assert rows[0]["current_score"] == 0.0
        assert rows[0]["failing"] is False

    def test_excludes_test_student(self):
        """Canvas's built-in 'Student, Test' is dropped."""
        args = self._base_args(
            students=[Student(user_id="1", sortable_name="Student, Test", sis_user_id=None, email=None)],
        )
        rows = merge_and_clean(**args)
        assert rows == []

    def test_excludes_unv_800_placeholder_course(self):
        """The UNV-800 placeholder course is dropped."""
        args = self._base_args(
            courses=[Course(course_id="10", sis_course_id="202530-UNV-800-OL-A", course_name="Placeholder")],
        )
        rows = merge_and_clean(**args)
        assert rows == []

    def test_missing_student_profile_excluded(self):
        """A row with no fetched profile (no name) is dropped."""
        args = self._base_args(students=[])
        rows = merge_and_clean(**args)
        assert rows == []

    def test_missing_course_excluded(self):
        """A row whose course isn't in the course list is dropped."""
        args = self._base_args(courses=[])
        rows = merge_and_clean(**args)
        assert rows == []

    def test_missing_stats_summary_activity_default_to_zero_none(self):
        """Absent submission/summary/activity data defaults to 0 / None."""
        args = self._base_args(submission_stats=[], summaries=[], activities=[])
        rows = merge_and_clean(**args)
        row = rows[0]
        assert row["missing"] == 0
        assert row["late"] == 0
        assert row["page_views"] == 0
        assert row["participations"] == 0
        assert row["last_pageview"] is None
        assert row["last_participation"] is None

    def test_student_in_two_courses_gets_two_rows_with_own_data(self):
        """Each (student, course) enrollment gets its own row, joined on both keys."""
        args = self._base_args(
            courses=[
                Course(course_id="10", sis_course_id="202530-THE-101-OL-A", course_name="Intro"),
                Course(course_id="11", sis_course_id="202530-ENG-102-OL-A", course_name="Writing"),
            ],
            enrollments=[
                Enrollment(user_id="1", course_id="10", current_score=50.0, enrollment_state="active"),
                Enrollment(user_id="1", course_id="11", current_score=90.0, enrollment_state="active"),
            ],
            submission_stats=[
                SubmissionStats(user_id="1", course_id="10", missing=2, late=1),
                SubmissionStats(user_id="1", course_id="11", missing=0, late=4),
            ],
        )
        rows = {r["sis_course_id"]: r for r in merge_and_clean(**args)}
        assert rows["202530-THE-101-OL-A"]["missing"] == 2
        assert rows["202530-ENG-102-OL-A"]["late"] == 4
        assert rows["202530-ENG-102-OL-A"]["failing"] is False

    def test_unicode_name_kept(self):
        """Accented names pass through unchanged."""
        args = self._base_args(
            students=[Student(user_id="1", sortable_name="Muñoz, José", sis_user_id="j1", email=None)],
        )
        assert merge_and_clean(**args)[0]["sortable_name"] == "Muñoz, José"


class TestToNumber:
    def test_coerces_strings_and_bad_values(self):
        """Numeric strings become floats; None and junk become 0.0."""
        assert _to_number("72.5") == 72.5
        assert _to_number(None) == 0.0
        assert _to_number("n/a") == 0.0
        assert _to_number([1]) == 0.0
