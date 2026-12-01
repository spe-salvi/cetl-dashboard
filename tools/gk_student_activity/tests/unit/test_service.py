"""Unit tests for gk_student_activity service functions (Canvas fetches, inactivity filter, row building)."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.gk_student_activity.models import Course, Enrollment, Student
from tools.gk_student_activity.service import (
    build_rows,
    fetch_all_enrollments,
    fetch_all_students,
    fetch_courses,
    find_inactive,
    paired_course_ids,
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


def _course(cid="10", sis="202710-THE-101-GK-A", name="Intro Theology") -> Course:
    """Shorthand for a Course model."""
    return Course(course_id=cid, sis_course_id=sis, course_name=name)


def _enr(uid="1", cid="10", state="active", last=None) -> Enrollment:
    """Shorthand for an Enrollment model."""
    return Enrollment(user_id=uid, course_id=cid, enrollment_state=state, last_activity_at=last)


class TestFetchCourses:
    async def test_keeps_only_marker_courses(self):
        """Only courses whose SIS id contains the marker are kept; the term id is sent to Canvas."""
        seen = []

        def handler(request):
            seen.append(request.url.params.get("enrollment_term_id"))
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202710-THE-101-GK-A", "name": "GK Theology"},
                {"id": 2, "sis_course_id": "202710-THE-101-OL-A", "name": "Online"},
                {"id": 3, "sis_course_id": None, "name": "Sandbox"},
            ])

        canvas = _client_with_handler(handler)
        try:
            courses = await fetch_courses(canvas, account_id=1, term_id=55, search_term="-GK")
        finally:
            await canvas.close()
        assert [c.course_id for c in courses] == ["1"]
        assert seen == ["55"]


class TestFetchAllEnrollments:
    async def test_drops_inactive_and_records_failed_course(self):
        """Inactive enrollments are dropped; a course that errors contributes nothing and is recorded."""
        def handler(request):
            if "/courses/11/" in request.url.path:
                return httpx.Response(404, json={"errors": "nope"})
            return httpx.Response(200, json=[
                {"user_id": 1, "course_id": 10, "enrollment_state": "active", "last_activity_at": None},
                {"user_id": 2, "course_id": 10, "enrollment_state": "inactive", "last_activity_at": None},
            ])

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            result = await fetch_all_enrollments(
                canvas, [_course("10"), _course("11", sis="202710-ENG-101-GK-A")],
                concurrency=5, failures=failures,
            )
        finally:
            await canvas.close()
        assert [e.user_id for e in result] == ["1"]
        assert len(failures) == 1
        assert failures[0]["stage"] == "enrollments"
        assert failures[0]["sis_course_id"] == "202710-ENG-101-GK-A"


class TestFindInactive:
    def test_returns_only_students_without_activity(self):
        """A student with a last_activity_at is left out."""
        result = find_inactive([_enr("1"), _enr("2", last="2027-01-20T10:00:00Z"), _enr("3", cid="11")])
        assert result == [("1", "10"), ("3", "11")]

    def test_duplicate_enrollment_counts_once_and_any_activity_wins(self):
        """Two enrollments in one course are one pair; activity on either means active."""
        assert find_inactive([_enr("1"), _enr("1")]) == [("1", "10")]
        assert find_inactive([_enr("1"), _enr("1", last="2027-01-20T10:00:00Z")]) == []

    def test_same_student_in_two_courses_is_judged_per_course(self):
        """Activity in one GK course doesn't hide inactivity in another."""
        result = find_inactive([_enr("1", cid="10", last="2027-01-20T10:00:00Z"), _enr("1", cid="11")])
        assert result == [("1", "11")]

    def test_aliased_course_folds_into_partner(self):
        """With CHM-115 aliased to CHM-110, a student in both is one pair, active if either is."""
        aliases = {"15": "10"}
        assert find_inactive([_enr("1", cid="10"), _enr("1", cid="15")], aliases) == [("1", "10")]
        assert find_inactive([_enr("1", cid="10"), _enr("1", cid="15", last="2027-01-20T10:00:00Z")], aliases) == []
        assert find_inactive([_enr("2", cid="15")], aliases) == [("2", "10")]


class TestPairedCourseIds:
    def test_maps_lab_to_lecture_in_same_term(self):
        """CHM-115 maps to the CHM-110 with the same term prefix; other courses are untouched."""
        courses = [
            _course("10", sis="202620-CHM-110-GK"),
            _course("15", sis="202620-CHM-115-GK"),
            _course("20", sis="202620-THE-115-GK"),
        ]
        assert paired_course_ids(courses) == {"15": "10"}

    def test_lab_without_its_lecture_is_left_alone(self):
        """No CHM-110 in the run means CHM-115 is reported on its own."""
        assert paired_course_ids([_course("15", sis="202620-CHM-115-GK")]) == {}


class TestFetchAllStudents:
    async def test_drops_and_records_failed_profiles(self):
        """A profile that errors is left out and recorded with its user id."""
        def handler(request):
            if request.url.path.endswith("/users/2"):
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"id": 1, "sortable_name": "Doe, Jane", "sis_user_id": "j1", "email": "j@x.com"})

        canvas = _client_with_handler(handler)
        failures: list[dict] = []
        try:
            students = await fetch_all_students(canvas, ["1", "2"], concurrency=5, failures=failures)
        finally:
            await canvas.close()
        assert [s.sortable_name for s in students] == ["Doe, Jane"]
        assert failures[0]["stage"] == "students"
        assert failures[0]["user_id"] == "2"


class TestBuildRows:
    def test_builds_sorted_rows_and_drops_unusable(self):
        """Rows sort by student name then course; the Test Student and students with no profile are dropped."""
        courses = [_course("10", sis="202710-THE-101-GK-A"), _course("11", sis="202710-ENG-101-GK-A", name="Writing")]
        students = [
            Student("1", "Zed, Zoe", "z1", "z@x.com"),
            Student("2", "adams, Al", "a1", None),
            Student("3", "Student, Test", None, None),
        ]
        inactive = [("1", "10"), ("2", "10"), ("1", "11"), ("3", "10"), ("4", "10")]

        rows = build_rows(courses, inactive, students)
        assert [(r["sortable_name"], r["sis_course_id"]) for r in rows] == [
            ("adams, Al", "202710-THE-101-GK-A"),
            ("Zed, Zoe", "202710-ENG-101-GK-A"),
            ("Zed, Zoe", "202710-THE-101-GK-A"),
        ]
        assert rows[1] == {
            "sortable_name": "Zed, Zoe", "sis_user_id": "z1", "email": "z@x.com",
            "sis_course_id": "202710-ENG-101-GK-A", "course_name": "Writing",
        }
