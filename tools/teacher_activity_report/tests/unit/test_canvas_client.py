"""
Unit tests for teacher_activity_report's sync CanvasClient (requests-based).

No mocking library beyond the stdlib is added as a new project dependency
— a small fake requests.Response stand-in plus monkeypatching the
client's own session.get is enough for this client's surface.
"""

from __future__ import annotations

import pytest
import requests

from tools.teacher_activity_report import canvas_client as canvas_client_mod
from tools.teacher_activity_report.canvas_client import CanvasClient
from tools.teacher_activity_report.exceptions import TeacherActivityCanvasError

BASE_URL = "https://canvas.test"


def _client(**kwargs) -> CanvasClient:
    """A client pointed at the fake Canvas host for account 1."""
    return CanvasClient(base_url=BASE_URL, token="tok", account_id=1, **kwargs)


class _FakeResponse:
    """Minimal requests.Response stand-in: JSON body, status, Link header and headers."""

    def __init__(self, json_data, status_code=200, links=None, headers=None):
        """Store the canned body, status code, parsed Link header and response headers."""
        self._json = json_data
        self.status_code = status_code
        self.links = links or {}
        self.headers = headers or {}

    def raise_for_status(self):
        """Raise requests.HTTPError for 4xx/5xx, like the real Response."""
        if self.status_code >= 400:
            resp = requests.Response()
            resp.status_code = self.status_code
            resp.headers = self.headers
            raise requests.HTTPError(response=resp)

    def json(self):
        """Return the canned JSON body."""
        return self._json


def _queue_responses(client: CanvasClient, responses: list[_FakeResponse], calls: list | None = None):
    """Monkeypatch client._session.get to return responses[0], then responses[1], ... and record each (url, params)."""
    it = iter(responses)

    def fake_get(url, params=None, timeout=None):
        """Hand back the next queued response."""
        if calls is not None:
            calls.append((url, params))
        return next(it)

    client._session.get = fake_get
    return client


@pytest.fixture
def no_sleep(monkeypatch):
    """Record retry back-off sleeps instead of actually sleeping."""
    sleeps: list[float] = []
    monkeypatch.setattr("tools.teacher_activity_report.canvas_client.time.sleep", lambda s: sleeps.append(s))
    return sleeps


class TestGetCourseIds:
    def test_returns_course_ids(self):
        """Course ids come back as strings."""
        client = _queue_responses(_client(), [_FakeResponse([{"id": 1}, {"id": 2}])])
        ids = client.get_course_ids(term_id=42, search_term="-OL-")
        assert ids == ["1", "2"]

    def test_follows_pagination_link(self):
        """Courses from every page are collected."""
        client = _queue_responses(_client(), [
            _FakeResponse([{"id": 1}], links={"next": {"url": f"{BASE_URL}/api/v1/accounts/1/courses?page=2"}}),
            _FakeResponse([{"id": 2}]),
        ])
        ids = client.get_course_ids(term_id=42, search_term="-OL-")
        assert ids == ["1", "2"]

    def test_sends_term_and_search_term_as_params(self):
        """The search term and term id go in the query params, so odd characters are encoded by requests."""
        calls = []
        client = _queue_responses(_client(), [_FakeResponse([])], calls)
        client.get_course_ids(term_id=42, search_term="A&B #1")
        url, params = calls[0]
        assert url == f"{BASE_URL}/api/v1/accounts/1/courses"
        assert params["search_term"] == "A&B #1"
        assert params["enrollment_term_id"] == 42

    def test_term_zero_omits_term_filter(self):
        """A falsy term id means 'all terms': no enrollment_term_id param is sent."""
        calls = []
        client = _queue_responses(_client(), [_FakeResponse([])], calls)
        client.get_course_ids(term_id=0, search_term="-OL-")
        assert "enrollment_term_id" not in calls[0][1]

    def test_skips_records_without_an_id(self):
        """A course record with a missing or null id is ignored."""
        client = _queue_responses(_client(), [_FakeResponse([{"id": 1}, {"id": None}, {}])])
        assert client.get_course_ids(term_id=1, search_term="x") == ["1"]


class TestPagination:
    def test_offset_pages_reissue_original_params(self):
        """Page 2 is requested with the original filters and page=2, not Canvas's (possibly filter-dropping) next URL."""
        calls = []
        client = _queue_responses(_client(), [
            _FakeResponse([{"id": 1}], links={"next": {"url": f"{BASE_URL}/api/v1/accounts/1/courses?page=2&per_page=10"}}),
            _FakeResponse([{"id": 2}]),
        ], calls)
        client.get_course_ids(term_id=42, search_term="-OL-")
        (url1, params1), (url2, params2) = calls
        assert url2 == url1 == f"{BASE_URL}/api/v1/accounts/1/courses"
        assert params1["page"] == 1 and params2["page"] == 2
        assert params2["search_term"] == "-OL-"
        assert params2["enrollment_term_id"] == 42
        assert params2["per_page"] == 100

    def test_bookmark_links_are_followed_verbatim(self):
        """Bookmark-style next links (which reject page=N) are followed exactly as Canvas sent them."""
        bookmark = f"{BASE_URL}/api/v1/courses/5/enrollments?page=bookmark:abc&per_page=100"
        bookmark2 = f"{BASE_URL}/api/v1/courses/5/enrollments?page=bookmark:def&per_page=100"
        calls = []
        client = _queue_responses(_client(), [
            _FakeResponse([{"user_id": 1}], links={"next": {"url": bookmark}}),
            _FakeResponse([{"user_id": 2}], links={"next": {"url": bookmark2}}),
            _FakeResponse([{"user_id": 3}]),
        ], calls)
        result = client.get_student_enrollments("5")
        assert [r["user_id"] for r in result] == [1, 2, 3]
        assert calls[1] == (bookmark, None)
        assert calls[2] == (bookmark2, None)

    def test_page_cap_stops_an_endless_endpoint(self, monkeypatch):
        """An endpoint that always sends a next link stops at the MAX_PAGES safety cap."""
        monkeypatch.setattr(canvas_client_mod, "MAX_PAGES", 3)
        endless = [_FakeResponse([{"id": i}], links={"next": {"url": f"{BASE_URL}/x?page={i + 1}"}}) for i in range(1, 11)]
        client = _queue_responses(_client(), endless)
        assert client.get_course_ids(term_id=1, search_term="x") == ["1", "2", "3"]


class TestGetCourseInfo:
    def test_returns_name_and_sis_id(self):
        """A course's name and SIS id are returned under the report's internal keys."""
        client = _queue_responses(_client(), [
            _FakeResponse({"name": "Theology 101", "sis_course_id": "THE-101-OL-A"}),
        ])
        info = client.get_course_info("10")
        assert info == {"course_name": "Theology 101", "sis_course_id": "THE-101-OL-A"}

    def test_non_object_response_returns_empty_dict(self):
        """If Canvas answers with a list instead of a course object, no info is returned."""
        client = _queue_responses(_client(), [_FakeResponse([])])
        assert client.get_course_info("10") == {}


class TestUsers:
    def test_get_teacher_ids_returns_pairs(self):
        """Each teacher in the course becomes a (course_id, user_id) pair."""
        client = _queue_responses(_client(), [_FakeResponse([{"id": 7}, {"id": 8}])])
        assert client.get_teacher_ids("5") == [("5", "7"), ("5", "8")]

    def test_get_teacher_ids_asks_for_teacher_enrollments_only(self):
        """The roster request is filtered to TeacherEnrollment."""
        calls = []
        client = _queue_responses(_client(), [_FakeResponse([])], calls)
        client.get_teacher_ids("5")
        assert calls[0][0] == f"{BASE_URL}/api/v1/courses/5/users"
        assert calls[0][1]["enrollment_role"] == "TeacherEnrollment"

    def test_get_user_info_returns_sortable_name_and_email(self):
        """A teacher's 'Last, First' name and email are returned."""
        client = _queue_responses(_client(), [
            _FakeResponse({"sortable_name": "Smith, John", "email": "js@x.edu"}),
        ])
        assert client.get_user_info("7") == {"teacher name": "Smith, John", "email": "js@x.edu"}


class TestRetryBehavior:
    def test_retries_on_5xx_then_succeeds(self, no_sleep):
        """A 500 is retried and the next good response is used."""
        client = _queue_responses(_client(), [
            _FakeResponse(None, status_code=500),
            _FakeResponse({"id": 10}),
        ])
        info = client.get_course_info("10")
        assert info["course_name"] == ""
        assert len(no_sleep) == 1

    def test_exhausts_retries_and_raises(self, no_sleep):
        """Six 500s in a row raise TeacherActivityCanvasError."""
        client = _queue_responses(_client(), [_FakeResponse(None, status_code=500) for _ in range(6)])
        with pytest.raises(TeacherActivityCanvasError, match="Failed after 6 attempts"):
            client.get_course_info("10")

    @pytest.mark.parametrize("status", [401, 403, 404])
    def test_client_errors_fail_immediately(self, no_sleep, status):
        """A 401/403/404 is raised on the first attempt, without back-off sleeps."""
        client = _queue_responses(_client(), [_FakeResponse(None, status_code=status)])
        with pytest.raises(TeacherActivityCanvasError, match=str(status)):
            client.get_course_info("10")
        assert no_sleep == []

    def test_network_error_is_retried(self, no_sleep):
        """A connection error is retried like a 5xx."""
        responses = iter([requests.ConnectionError("reset"), _FakeResponse({"name": "C"})])
        client = _client()

        def fake_get(url, params=None, timeout=None):
            """Raise the first time, then succeed."""
            item = next(responses)
            if isinstance(item, Exception):
                raise item
            return item

        client._session.get = fake_get
        assert client.get_course_info("10")["course_name"] == "C"

    def test_429_honors_numeric_retry_after(self, no_sleep):
        """A 429 waits the number of seconds Canvas's Retry-After asks for."""
        client = _queue_responses(_client(), [
            _FakeResponse(None, status_code=429, headers={"Retry-After": "3"}),
            _FakeResponse({"id": 10}),
        ])
        client.get_course_info("10")
        assert 3.0 in no_sleep

    def test_429_falls_back_on_malformed_retry_after(self, no_sleep):
        """Regression test for the reference tool's documented bugfix: Retry-After can be
        an HTTP-date string, and a naive float() parse would crash instead of retrying."""
        client = _queue_responses(_client(), [
            _FakeResponse(None, status_code=429, headers={"Retry-After": "not-a-number-or-date"}),
            _FakeResponse({"id": 10}),
        ])
        client.get_course_info("10")
        assert no_sleep  # fell back to the exponential delay rather than raising

    def test_429_parses_http_date_retry_after(self, no_sleep):
        """An HTTP-date Retry-After is converted to seconds and capped at 60."""
        client = _queue_responses(_client(), [
            _FakeResponse(None, status_code=429, headers={"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}),
            _FakeResponse({"id": 10}),
        ])
        client.get_course_info("10")
        assert no_sleep and no_sleep[0] == 60.0


class TestGetSubmissionsWithComments:
    def test_includes_comments_and_assignment(self):
        """Submissions come back with their comments and embedded assignment."""
        client = _queue_responses(_client(), [
            _FakeResponse([{"user_id": 1, "submission_comments": [], "assignment": {"name": "HW1"}}]),
        ])
        result = client.get_submissions_with_comments("10")
        assert result[0]["assignment"]["name"] == "HW1"

    def test_requests_all_students_with_comment_and_assignment_includes(self):
        """The request asks for every student and includes comments + assignment."""
        calls = []
        client = _queue_responses(_client(), [_FakeResponse([])], calls)
        client.get_submissions_with_comments("10")
        url, params = calls[0]
        assert url == f"{BASE_URL}/api/v1/courses/10/students/submissions"
        assert params["student_ids[]"] == "all"
        assert params["include[]"] == ["submission_comments", "assignment"]
