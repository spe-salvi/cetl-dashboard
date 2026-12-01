"""Unit tests for teacher_activity_report's service pipeline: formatting, comment stats, scraping, and per-item failure handling."""

from __future__ import annotations

import json
import threading

import pandas as pd
import pytest
import requests

from tools.teacher_activity_report import service
from tools.teacher_activity_report.exceptions import ScrapingError, TeacherActivityCanvasError
from tools.teacher_activity_report.service import (
    _build_comment_stats,
    _build_frame,
    _fetch_activity_frames,
    _fetch_course_comment_data,
    _fetch_one_course_comment_data,
    _fetch_teacher_pairs,
    _format,
    _scrape_activity_table,
    run_report,
)


def _sample_df(**overrides) -> pd.DataFrame:
    """One merged pre-format row, as _build_frame produces it, with any columns overridden."""
    data = {
        "teacher name": ["Smith, John"],
        "email": ["jsmith@example.edu"],
        "course_name": ["Theology 501"],
        "sis_course_id": ["THE-501-OL-1A"],
        "Student": ["Doe, Jane"],
        "Current Score": ["92"],
        "Final Score": ["91"],
        "Last Student Interaction": ["2026-05-01"],
        "Ungraded Assignments": ["2"],
        "user_id": ["99"],
        "course_id": ["101"],
    }
    data.update(overrides)
    return pd.DataFrame(data)


# ---------------------------------------------------------------------------
# _format
# ---------------------------------------------------------------------------

class TestFormat:
    def test_renames_and_returns_rows(self):
        """Internal column names are renamed to the report's display headers."""
        rows = _format(_sample_df())
        assert len(rows) == 1
        row = rows[0]
        assert row["Teacher Name"] == "Smith, John"
        assert "teacher name" not in row

    def test_drops_email_and_ids(self):
        """Email, Canvas ids and Final Score never reach the report."""
        rows = _format(_sample_df())
        row = rows[0]
        for col in ("email", "user_id", "course_id", "Final Score"):
            assert col not in row

    def test_output_column_order(self):
        """Columns come out in the report's fixed order, starting with the course and teacher."""
        rows = _format(_sample_df())
        expected_prefix = ["SIS Course ID", "Course Name", "Teacher Name", "Student Name", "Current Score"]
        assert list(rows[0].keys())[:5] == expected_prefix

    def test_removes_test_student(self):
        """Canvas's built-in 'Test Student' rows are filtered out."""
        df = _sample_df(**{
            "Student": ["Test Student", "Doe, Jane"],
            "teacher name": ["T, One", "T, One"],
            "email": ["a@b.com", "a@b.com"],
            "course_name": ["Theology 501", "Theology 501"],
            "sis_course_id": ["THE-501-OL-1A", "THE-501-OL-1A"],
            "Current Score": ["0", "92"],
            "Final Score": ["0", "91"],
            "Last Student Interaction": ["2026-05-01", "2026-05-01"],
            "Ungraded Assignments": ["0", "2"],
            "user_id": ["1", "99"],
            "course_id": ["101", "101"],
        })
        rows = _format(df)
        names = [r["Student Name"] for r in rows]
        assert "Test Student" not in names
        assert "Doe, Jane" in names

    def test_removes_unv800_courses(self):
        """Rows from the UNV-800 placeholder course are filtered out."""
        df = _sample_df(**{
            "sis_course_id": ["UNV-800-OL-1", "THE-501-OL-1A"],
            "Student": ["Doe, Jane", "Smith, Bob"],
            "teacher name": ["T, One", "T, Two"],
            "email": ["a@b.com", "c@d.com"],
            "course_name": ["UNV", "THE"],
            "Current Score": ["90", "85"],
            "Final Score": ["89", "84"],
            "Last Student Interaction": ["2026-05-01", "2026-05-02"],
            "Ungraded Assignments": ["1", "0"],
            "user_id": ["1", "2"],
            "course_id": ["1", "2"],
        })
        rows = _format(df)
        assert [r["SIS Course ID"] for r in rows] == ["THE-501-OL-1A"]

    def test_empty_dataframe_returns_empty_list(self):
        """No scraped rows means an empty report, not an error."""
        df = pd.DataFrame(columns=["Student", "sis_course_id"])
        assert _format(df) == []

    def test_null_sis_course_id_is_kept_without_crashing(self):
        """A course Canvas reports with a null SIS id stays in the report instead of crashing the filter."""
        rows = _format(_sample_df(sis_course_id=[None]))
        assert len(rows) == 1
        assert rows[0]["SIS Course ID"] is None

    def test_all_nan_sis_course_id_column_does_not_crash(self):
        """A float/NaN-only SIS id column (no course info came back) doesn't break the UNV-800 filter."""
        rows = _format(_sample_df(sis_course_id=[float("nan")]))
        assert len(rows) == 1
        assert rows[0]["SIS Course ID"] is None

    def test_missing_columns_become_none_not_nan(self):
        """When frames had different columns, the gaps come out as None so the rows are valid JSON."""
        a = _sample_df()
        b = _sample_df(Student=["Roe, Rick"]).drop(columns=["Ungraded Assignments"])
        rows = _format(pd.concat([a, b], ignore_index=True))
        assert rows[1]["Ungraded Assignments"] is None
        json.dumps(rows, allow_nan=False)

    def test_unicode_names_pass_through(self):
        """Accented and non-Latin names are kept exactly as scraped."""
        rows = _format(_sample_df(Student=["Muñoz, José"], **{"teacher name": ["Ōta, 花子"]}))
        assert rows[0]["Student Name"] == "Muñoz, José"
        assert rows[0]["Teacher Name"] == "Ōta, 花子"


# ---------------------------------------------------------------------------
# _build_comment_stats
# ---------------------------------------------------------------------------

class TestBuildCommentStats:
    def test_counts_only_this_teachers_comments(self):
        """Comments by other authors (students, other teachers) are not counted."""
        submissions = [{
            "user_id": 1, "assignment": {"name": "HW1"},
            "submission_comments": [
                {"author_id": 10, "created_at": "2026-01-01T00:00:00Z"},
                {"author_id": 99, "created_at": "2026-01-02T00:00:00Z"},
            ],
        }]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats["1"]["count"] == 1

    def test_tracks_most_recent_comment_and_assignment(self):
        """The latest comment's date and assignment are kept, summed across submissions."""
        submissions = [
            {"user_id": 1, "assignment": {"name": "HW1"}, "submission_comments": [
                {"author_id": 10, "created_at": "2026-01-01T00:00:00Z"},
            ]},
            {"user_id": 1, "assignment": {"name": "HW2"}, "submission_comments": [
                {"author_id": 10, "created_at": "2026-03-01T00:00:00Z"},
            ]},
        ]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats["1"]["count"] == 2
        assert stats["1"]["last_assignment"] == "HW2"
        assert stats["1"]["last_date"] == "2026-03-01 00:00 UTC"

    def test_student_with_no_teacher_comments_excluded(self):
        """A student with no comments from this teacher has no entry at all."""
        submissions = [{"user_id": 1, "assignment": {}, "submission_comments": []}]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats == {}

    def test_string_teacher_id_matches_integer_author_id(self):
        """Teacher ids arrive as strings while Canvas author ids are ints; they still match."""
        submissions = [{"user_id": 1, "assignment": {"name": "HW1"},
                        "submission_comments": [{"author_id": 10, "created_at": "2026-01-01T00:00:00Z"}]}]
        assert _build_comment_stats(submissions, teacher_id="10", enrollment_map={})["1"]["count"] == 1

    def test_offset_timestamp_is_converted_to_utc(self):
        """A timestamp with a timezone offset is shown in UTC."""
        submissions = [{"user_id": 1, "assignment": {"name": "HW1"},
                        "submission_comments": [{"author_id": 10, "created_at": "2026-01-01T20:30:00-05:00"}]}]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats["1"]["last_date"] == "2026-01-02 01:30 UTC"

    def test_comment_without_timestamp_is_counted_but_has_no_date(self):
        """A comment missing created_at still counts, with blank date and assignment."""
        submissions = [{"user_id": 1, "assignment": {"name": "HW1"},
                        "submission_comments": [{"author_id": 10, "created_at": None}]}]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats["1"] == {"count": 1, "last_date": "", "last_assignment": ""}

    def test_unparseable_timestamp_is_left_as_is(self):
        """A timestamp that isn't ISO 8601 is passed through rather than raising."""
        submissions = [{"user_id": 1, "assignment": {"name": "HW1"},
                        "submission_comments": [{"author_id": 10, "created_at": "yesterday"}]}]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert stats["1"]["last_date"] == "yesterday"

    def test_null_assignment_and_comments_are_tolerated(self):
        """Null `assignment` and null `submission_comments` from Canvas don't raise."""
        submissions = [
            {"user_id": 1, "assignment": None, "submission_comments": None},
            {"user_id": 2, "assignment": None,
             "submission_comments": [{"author_id": 10, "created_at": "2026-01-01T00:00:00Z"}]},
        ]
        stats = _build_comment_stats(submissions, teacher_id=10, enrollment_map={})
        assert list(stats) == ["2"]
        assert stats["2"]["last_assignment"] == ""


# ---------------------------------------------------------------------------
# _scrape_activity_table
# ---------------------------------------------------------------------------

class _FakeResponse:
    """Minimal stand-in for a requests.Response from the teacher-activity page."""

    def __init__(self, text, url="https://canvas.test/users/1/teacher_activity/course/10", error=None):
        """Store the page body, the final URL after redirects, and an optional HTTP error to raise."""
        self.text = text
        self.url = url
        self._error = error

    def raise_for_status(self):
        """Raise the configured HTTP error, if any."""
        if self._error:
            raise self._error


class _FakeRequester:
    """Stand-in for a requests.Session that returns one canned response (or raises)."""

    def __init__(self, response=None, exc=None):
        """Keep the response to return, or the exception to raise, on get()."""
        self._response = response
        self._exc = exc
        self.calls = []

    def get(self, url, cookies=None, timeout=None):
        """Record the URL and return the canned response."""
        self.calls.append(url)
        if self._exc:
            raise self._exc
        return self._response


_TABLE_HTML = """
<table>
  <tr><th>Student</th><th>Current Score</th></tr>
  <tr><td>Doe, Jane</td><td>92</td></tr>
  <tr><td>Roe, Rick</td><td></td></tr>
</table>
"""


class TestScrapeActivityTable:
    def test_parses_table_into_dataframe(self):
        """The page's table headers become columns and each body row becomes a row."""
        df = _scrape_activity_table("https://canvas.test", "1", "10", {}, session=_FakeRequester(_FakeResponse(_TABLE_HTML)))
        assert list(df.columns) == ["Student", "Current Score"]
        assert df["Student"].tolist() == ["Doe, Jane", "Roe, Rick"]
        assert df.iloc[1]["Current Score"] == ""

    def test_requests_the_teacher_activity_url(self):
        """The scraper hits /users/:teacher/teacher_activity/course/:course."""
        requester = _FakeRequester(_FakeResponse(_TABLE_HTML))
        _scrape_activity_table("https://canvas.test", "7", "42", {}, session=requester)
        assert requester.calls == ["https://canvas.test/users/7/teacher_activity/course/42"]

    def test_no_table_but_not_login_returns_empty_df(self):
        """A page with no table (teacher has no students) yields an empty frame."""
        df = _scrape_activity_table("https://canvas.test", "1", "10", {}, session=_FakeRequester(_FakeResponse("<html>nothing here</html>")))
        assert df.empty

    def test_login_redirect_raises_scraping_error(self):
        """Being redirected to /login raises a ScrapingError mentioning login."""
        html = "<html>please log in</html>"
        with pytest.raises(ScrapingError, match="login"):
            _scrape_activity_table(
                "https://canvas.test", "1", "10", {},
                session=_FakeRequester(_FakeResponse(html, url="https://canvas.test/login")),
            )

    def test_login_form_in_body_raises_scraping_error(self):
        """A login form served at the original URL (no redirect) is also detected."""
        html = '<html><form id="log_in"></form></html>'
        with pytest.raises(ScrapingError, match="login"):
            _scrape_activity_table("https://canvas.test", "1", "10", {}, session=_FakeRequester(_FakeResponse(html)))

    def test_http_error_raises_scraping_error_without_login(self):
        """A 404/500 from the page is a ScrapingError that does not look like a login failure."""
        resp = _FakeResponse("", error=requests.HTTPError("404 Client Error"))
        with pytest.raises(ScrapingError) as info:
            _scrape_activity_table("https://canvas.test", "1", "10", {}, session=_FakeRequester(resp))
        assert "login" not in str(info.value).lower()

    def test_connection_error_raises_scraping_error(self):
        """A network failure is wrapped in ScrapingError."""
        requester = _FakeRequester(exc=requests.ConnectionError("reset"))
        with pytest.raises(ScrapingError, match="Request failed"):
            _scrape_activity_table("https://canvas.test", "1", "10", {}, session=requester)


# ---------------------------------------------------------------------------
# Fake Canvas client for the pipeline functions
# ---------------------------------------------------------------------------

class _FakeCanvasClient:
    """In-memory stand-in for the sync CanvasClient; any method can be told to fail for given ids."""

    def __init__(self, submissions=None, enrollments=None, *, course_ids=(), teachers=None,
                 fail_teachers=(), fail_comments=(), fail_users=()):
        """Set the canned data and which course/user ids should raise TeacherActivityCanvasError."""
        self._submissions = submissions or []
        self._enrollments = enrollments or []
        self._course_ids = list(course_ids)
        self._teachers = teachers or {}
        self._fail_teachers = set(fail_teachers)
        self._fail_comments = set(fail_comments)
        self._fail_users = set(fail_users)

    def get_course_ids(self, term_id, search_term):
        """Return the canned course ids."""
        return list(self._course_ids)

    def get_teacher_ids(self, course_id):
        """Return (course_id, teacher_id) pairs, or fail for configured courses."""
        if course_id in self._fail_teachers:
            raise TeacherActivityCanvasError(f"Canvas returned 403 for course {course_id}")
        return [(course_id, tid) for tid in self._teachers.get(course_id, [])]

    def get_user_info(self, user_id):
        """Return a teacher's sortable name and email, or fail for configured users."""
        if user_id in self._fail_users:
            raise TeacherActivityCanvasError(f"Canvas returned 404 for user {user_id}")
        return {"teacher name": f"Teacher {user_id}", "email": f"t{user_id}@x.edu"}

    def get_course_info(self, course_id):
        """Return a course's name and SIS id."""
        return {"course_name": f"Course {course_id}", "sis_course_id": f"SIS-{course_id}-OL-"}

    def get_submissions_with_comments(self, course_id):
        """Return the canned submissions, or fail for configured courses."""
        if course_id in self._fail_comments:
            raise TeacherActivityCanvasError("timeout")
        return self._submissions

    def get_student_enrollments(self, course_id):
        """Return the canned student enrollments."""
        return self._enrollments


class TestFetchOneCourseCommentData:
    def test_indexes_both_sortable_and_display_name(self):
        """A student can be matched by either 'Last, First' or 'First Last'."""
        enrollments = [{"user_id": 1, "user": {"sortable_name": "Doe, Jane", "name": "Jane Doe"}}]
        client = _FakeCanvasClient(submissions=[], enrollments=enrollments)
        result = _fetch_one_course_comment_data(client, "10")
        assert result["name_to_uid"]["Doe, Jane"] == "1"
        assert result["name_to_uid"]["Jane Doe"] == "1"

    def test_skips_records_with_no_user_object(self):
        """An enrollment without a `user` sub-object is ignored."""
        # A missing user_id still stringifies truthy ("None"), matching the
        # reference tool's ported behavior — only a genuinely-empty `user`
        # sub-object is skipped.
        enrollments = [{"user_id": 2, "user": {}}]
        client = _FakeCanvasClient(submissions=[], enrollments=enrollments)
        result = _fetch_one_course_comment_data(client, "10")
        assert result["enrollment_map"] == {}

    def test_returns_submissions_unchanged(self):
        """The course's submissions are passed through for the comment stats step."""
        subs = [{"user_id": 1, "submission_comments": []}]
        result = _fetch_one_course_comment_data(_FakeCanvasClient(submissions=subs), "10")
        assert result["submissions"] == subs


class TestFetchTeacherPairs:
    def test_collects_pairs_from_every_course(self):
        """Each course's teachers become (course, teacher) pairs."""
        client = _FakeCanvasClient(teachers={"1": ["10"], "2": ["20", "21"]})
        pairs = _fetch_teacher_pairs(client, ["1", "2"], max_workers=2)
        assert sorted(pairs) == [("1", "10"), ("2", "20"), ("2", "21")]

    def test_one_failing_course_is_skipped_and_warned(self):
        """A course whose roster fails is skipped with a warning naming it; other courses still load."""
        client = _FakeCanvasClient(teachers={"1": ["10"], "2": ["20"]}, fail_teachers={"2"})
        warnings = []
        pairs = _fetch_teacher_pairs(client, ["1", "2"], max_workers=2, warn=warnings.append)
        assert pairs == [("1", "10")]
        assert len(warnings) == 1
        assert "course 2" in warnings[0]


class TestFetchCourseCommentData:
    def test_failing_course_gets_empty_data_and_a_warning(self):
        """A course whose submissions fail gets empty comment data (counts show 0) and a warning."""
        client = _FakeCanvasClient(fail_comments={"2"})
        warnings = []
        result = _fetch_course_comment_data(client, ["1", "2"], max_workers=2, warn=warnings.append)
        assert result["2"] == {"submissions": [], "enrollment_map": {}, "name_to_uid": {}}
        assert "1" in result
        assert len(warnings) == 1 and "course 2" in warnings[0]


def _scraped(*students):
    """A scraped activity table frame with one row per student name."""
    return pd.DataFrame({
        "Student": list(students),
        "Current Score": ["90"] * len(students),
        "Last Student Interaction": ["2026-05-01"] * len(students),
        "Ungraded Assignments": ["0"] * len(students),
    })


class TestBuildFrame:
    def test_adds_teacher_course_and_comment_columns(self, monkeypatch):
        """Scraped rows get teacher/course info, and matched students get this teacher's comment stats."""
        comment_data = {
            "submissions": [{"user_id": 1, "assignment": {"name": "HW1"},
                             "submission_comments": [{"author_id": 10, "created_at": "2026-02-01T00:00:00Z"}]}],
            "enrollment_map": {"1": "Doe, Jane"},
            "name_to_uid": {"Doe, Jane": "1"},
        }
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: _scraped("Doe, Jane", "Unknown, Kid"))
        df = _build_frame(_FakeCanvasClient(), "https://c", {}, "5", "10", threading.Event(), None, comment_data)
        jane, kid = df.to_dict(orient="records")
        assert jane["teacher name"] == "Teacher 10"
        assert jane["sis_course_id"] == "SIS-5-OL-"
        assert jane["Professor Comment Count"] == 1
        assert jane["Last Commented Assignment"] == "HW1"
        assert kid["Professor Comment Count"] == 0
        assert kid["Last Professor Comment"] == ""

    def test_aborted_pair_does_no_work(self, monkeypatch):
        """Once the abort event is set, a pair returns an empty frame without calling Canvas."""
        def explode(*a, **k):
            """Fails the test if scraping is attempted."""
            raise AssertionError("should not scrape")
        monkeypatch.setattr(service, "_scrape_activity_table", explode)
        abort = threading.Event()
        abort.set()
        assert _build_frame(_FakeCanvasClient(fail_users={"10"}), "https://c", {}, "5", "10", abort).empty

    def test_empty_table_returns_empty_frame(self, monkeypatch):
        """A pair whose page has no table contributes nothing."""
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: pd.DataFrame())
        assert _build_frame(_FakeCanvasClient(), "https://c", {}, "5", "10", threading.Event()).empty


class TestFetchActivityFrames:
    def test_failing_pair_is_skipped_and_warned(self, monkeypatch):
        """One pair's Canvas error (e.g. teacher 404) skips that pair with a warning; the rest still scrape."""
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: _scraped("Doe, Jane"))
        warnings = []
        frames = _fetch_activity_frames(
            _FakeCanvasClient(fail_users={"11"}), "https://c", {}, [("5", "10"), ("5", "11")],
            max_workers=2, warn=warnings.append,
        )
        assert len(frames) == 1
        assert len(warnings) == 1
        assert "course 5 / teacher 11" in warnings[0]

    def test_non_login_scraping_error_is_skipped_and_warned(self, monkeypatch):
        """A page that fails to load (not a login page) skips just that pair."""
        def scrape(base_url, user_id, course_id, cookies, session=None):
            """Fail for teacher 11 only."""
            if user_id == "11":
                raise ScrapingError("Request failed for x: 500")
            return _scraped("Doe, Jane")
        monkeypatch.setattr(service, "_scrape_activity_table", scrape)
        warnings = []
        frames = _fetch_activity_frames(
            _FakeCanvasClient(), "https://c", {}, [("5", "10"), ("5", "11")], max_workers=1, warn=warnings.append,
        )
        assert len(frames) == 1
        assert warnings and "teacher 11" in warnings[0]

    def test_login_page_aborts_the_whole_run(self, monkeypatch):
        """A login page means the session is dead, so the run stops with a ScrapingError."""
        def scrape(*a, **k):
            """Always return the login page."""
            raise ScrapingError("Canvas returned a login page")
        monkeypatch.setattr(service, "_scrape_activity_table", scrape)
        with pytest.raises(ScrapingError, match="login"):
            _fetch_activity_frames(_FakeCanvasClient(), "https://c", {}, [("5", "10"), ("6", "11")], max_workers=1)

    def test_preset_abort_event_skips_all_pairs(self, monkeypatch):
        """If the caller's stop event is already set (job cancelled), nothing is scraped."""
        calls = []
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: calls.append(a) or _scraped("X"))
        abort = threading.Event()
        abort.set()
        frames = _fetch_activity_frames(_FakeCanvasClient(), "https://c", {}, [("5", "10")], max_workers=1, abort=abort)
        assert frames == []
        assert calls == []


class TestRunReport:
    def test_end_to_end_produces_formatted_rows_and_progress(self, monkeypatch):
        """The full pipeline returns formatted rows for every pair and reports each phase."""
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: _scraped("Doe, Jane"))
        client = _FakeCanvasClient(course_ids=["1", "2"], teachers={"1": ["10"], "2": ["20"]})
        messages = []
        rows = run_report(client, "https://c", {}, term_id=1, search_term="-OL-",
                          max_workers=2, comment_workers=1, progress=messages.append)
        assert sorted(r["SIS Course ID"] for r in rows) == ["SIS-1-OL-", "SIS-2-OL-"]
        assert set(rows[0]) == {
            "SIS Course ID", "Course Name", "Teacher Name", "Student Name", "Current Score",
            "Last Student Interaction", "Ungraded Assignments",
            "Professor Comment Count", "Last Professor Comment", "Last Commented Assignment",
        }
        assert messages[0] == "Fetching courses matching '-OL-'..."
        assert any("Scraping activity tables for 2" in m for m in messages)

    def test_no_courses_returns_empty(self, monkeypatch):
        """A term with no matching courses returns no rows rather than failing."""
        rows = run_report(_FakeCanvasClient(), "https://c", {}, term_id=1, search_term="-OL-")
        assert rows == []

    def test_partial_failures_still_return_other_rows(self, monkeypatch):
        """A course whose roster fails is warned about while the other course's rows are returned."""
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: _scraped("Doe, Jane"))
        client = _FakeCanvasClient(course_ids=["1", "2"], teachers={"1": ["10"], "2": ["20"]}, fail_teachers={"2"})
        warnings = []
        rows = run_report(client, "https://c", {}, term_id=1, search_term="-OL-", warn=warnings.append)
        assert [r["SIS Course ID"] for r in rows] == ["SIS-1-OL-"]
        assert len(warnings) == 1

    def test_stop_before_scraping_returns_empty(self, monkeypatch):
        """A run whose stop event is set (cancelled) returns no rows and does not scrape."""
        calls = []
        monkeypatch.setattr(service, "_scrape_activity_table", lambda *a, **k: calls.append(a) or _scraped("X"))
        stop = threading.Event()
        stop.set()
        client = _FakeCanvasClient(course_ids=["1"], teachers={"1": ["10"]})
        assert run_report(client, "https://c", {}, term_id=1, search_term="-OL-", stop=stop) == []
        assert calls == []
