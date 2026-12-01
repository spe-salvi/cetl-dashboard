"""
Unit tests for CourseService, GradebookJobService, and GradebookService.
No live Canvas instance or real HTTP calls required. Ported from the
reference's tests/test_services.py + tests/conftest.py fixtures.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tools.gradebook_export.models import (
    Course,
    GradebookExport,
    GradebookJobResponse,
    WorkflowState,
)
from tools.gradebook_export.service import (
    CourseService,
    GradebookJobService,
    GradebookService,
    write_archive,
)


@pytest.fixture
def mock_client():
    """A fake CanvasClient whose export starts, completes on first poll, and downloads a small CSV."""
    client = MagicMock()
    client.post_web.return_value = {
        "attachment_id": "1001",
        "progress_id": "2001",
        "filename": "2026-05-01_Grades-BUS-601.csv",
    }
    client.get.return_value = {
        "id": 2001,
        "workflow_state": "completed",
        "completion": 100.0,
        "message": None,
        "results": None,
    }
    client.download_web.return_value = b"student_id,grade\n001,A\n"
    return client


@pytest.fixture
def sample_courses():
    """Two available courses to export."""
    return [
        Course(id=101, name="Business Ethics", course_code="BUS-601-OL",
               account_id=1, workflow_state=WorkflowState.AVAILABLE),
        Course(id=102, name="Theology 101", course_code="THE-101-A",
               account_id=1, workflow_state=WorkflowState.AVAILABLE),
    ]


@pytest.fixture
def sample_job():
    """A started-export envelope matching mock_client's responses."""
    return GradebookJobResponse(attachment_id=1001, progress_id=2001, filename="2026-05-01_Grades-BUS-601.csv")


# ── CourseService ────────────────────────────────────────────────────────

def test_list_courses_filters_available(mock_client):
    """Deleted courses are dropped from the course list by default."""
    available = {"id": 1, "name": "Course A", "course_code": "A", "account_id": 1, "workflow_state": "available"}
    deleted = {"id": 2, "name": "Course B", "course_code": "B", "account_id": 1, "workflow_state": "deleted"}
    mock_client.paginate.return_value = iter([available, deleted])

    svc = CourseService(mock_client, account_id=1)
    courses = svc.list_courses()

    assert len(courses) == 1
    assert courses[0].id == 1


def test_list_courses_passes_term_id(mock_client):
    """A term id is passed to Canvas as enrollment_term_id."""
    mock_client.paginate.return_value = iter([])
    svc = CourseService(mock_client, account_id=1)
    svc.list_courses(enrollment_term_id=118)

    _, kwargs = mock_client.paginate.call_args
    assert kwargs.get("enrollment_term_id") == 118


def test_list_courses_no_term_filter_by_default(mock_client):
    """With no term id, no enrollment_term_id filter is sent."""
    mock_client.paginate.return_value = iter([])
    svc = CourseService(mock_client, account_id=1)
    svc.list_courses()

    _, kwargs = mock_client.paginate.call_args
    assert "enrollment_term_id" not in kwargs


def test_list_courses_requests_available_courses_with_enrollments(mock_client):
    """By default only 'available' (published) courses are requested, from the configured account."""
    mock_client.paginate.return_value = iter([])
    CourseService(mock_client, account_id=7).list_courses()

    args, kwargs = mock_client.paginate.call_args
    assert args == ("accounts/7/courses",)
    assert kwargs["state[]"] == ["available"]
    assert kwargs["with_enrollments"] is True


def test_list_courses_can_keep_deleted_courses(mock_client):
    """exclude_deleted=False returns deleted courses too."""
    mock_client.paginate.return_value = iter([
        {"id": 1, "workflow_state": "available"},
        {"id": 2, "workflow_state": "deleted"},
    ])
    courses = CourseService(mock_client, account_id=1).list_courses(exclude_deleted=False)
    assert [c.id for c in courses] == [1, 2]


def test_list_courses_empty_state_list_sends_no_state_filter(mock_client):
    """Passing state=[] means 'any state', so no state[] param is sent."""
    mock_client.paginate.return_value = iter([])
    CourseService(mock_client, account_id=1).list_courses(state=[])
    _, kwargs = mock_client.paginate.call_args
    assert "state[]" not in kwargs


def test_list_courses_propagates_canvas_errors(mock_client):
    """A Canvas error while listing courses (e.g. 401) is raised so the whole run fails once."""
    from tools.gradebook_export.exceptions import GradebookCanvasError

    mock_client.paginate.side_effect = GradebookCanvasError(401, "expired")
    with pytest.raises(GradebookCanvasError):
        CourseService(mock_client, account_id=1).list_courses()


# ── GradebookJobService ─────────────────────────────────────────────────

def test_trigger_returns_job_response(mock_client, sample_courses):
    """trigger POSTs to the course's gradebook_csv endpoint and parses the ids."""
    svc = GradebookJobService(mock_client)
    job = svc.trigger(sample_courses[0])

    assert job.attachment_id == 1001
    assert job.progress_id == 2001
    mock_client.post_web.assert_called_once_with("courses/101/gradebook_csv")


def test_poll_until_done_returns_on_completed(mock_client, sample_job):
    """Polling returns the Progress as soon as Canvas reports completed."""
    svc = GradebookJobService(mock_client)
    with patch("time.sleep"):
        progress = svc.poll_until_done(sample_job)
    assert progress.succeeded is True


def test_poll_until_done_raises_on_failed(mock_client, sample_job):
    """A Canvas export that ends 'failed' raises RuntimeError."""
    mock_client.get.return_value = {
        "id": 2001, "workflow_state": "failed", "completion": 0.0,
        "message": "Canvas error", "results": None,
    }
    svc = GradebookJobService(mock_client)

    with patch("time.sleep"), pytest.raises(RuntimeError, match="failed"):
        svc.poll_until_done(sample_job)


def test_poll_until_done_error_message_uses_plain_state_value(mock_client, sample_job):
    """Regression test for the preserved historical fix — see models.py's docstring."""
    mock_client.get.return_value = {
        "id": 2001, "workflow_state": "failed", "completion": 0.0,
        "message": "Canvas error", "results": None,
    }
    svc = GradebookJobService(mock_client)

    with patch("time.sleep"):
        with pytest.raises(RuntimeError) as exc_info:
            svc.poll_until_done(sample_job)

    assert "ProgressState.FAILED" not in str(exc_info.value)
    assert "'failed'" in str(exc_info.value)


def test_poll_until_done_raises_on_timeout(mock_client, sample_job):
    """An export still running at poll_max_wait raises TimeoutError."""
    mock_client.get.return_value = {
        "id": 2001, "workflow_state": "running", "completion": 50.0,
        "message": None, "results": None,
    }
    svc = GradebookJobService(mock_client, poll_initial_wait=0, poll_interval=1, poll_max_wait=5)

    with patch("time.sleep"), pytest.raises(TimeoutError):
        svc.poll_until_done(sample_job)


def test_poll_until_done_keeps_polling_until_completed(mock_client, sample_job):
    """Queued and running states are polled through until Canvas reports completed."""
    mock_client.get.side_effect = [
        {"id": 2001, "workflow_state": "queued", "completion": 0},
        {"id": 2001, "workflow_state": "running", "completion": 50},
        {"id": 2001, "workflow_state": "completed", "completion": 100},
    ]
    svc = GradebookJobService(mock_client, poll_initial_wait=0, poll_interval=1, poll_max_wait=60)
    with patch("time.sleep"):
        progress = svc.poll_until_done(sample_job)
    assert progress.succeeded is True
    assert mock_client.get.call_count == 3
    mock_client.get.assert_called_with("progress/2001")


def test_poll_until_done_timeout_stops_at_max_wait(mock_client, sample_job):
    """A stuck export is polled only until poll_max_wait, then raises TimeoutError naming the limit."""
    mock_client.get.return_value = {"id": 2001, "workflow_state": "running", "completion": 10}
    svc = GradebookJobService(mock_client, poll_initial_wait=2, poll_interval=4, poll_max_wait=10)
    with patch("time.sleep"), pytest.raises(TimeoutError, match="within 10s"):
        svc.poll_until_done(sample_job)
    # elapsed 2 -> 6 -> 10: three fetches before the limit is hit.
    assert mock_client.get.call_count == 3


def test_poll_until_done_propagates_canvas_errors(mock_client, sample_job):
    """A Canvas error while polling (e.g. 404 progress) is raised, not swallowed."""
    from tools.gradebook_export.exceptions import GradebookCanvasError

    mock_client.get.side_effect = GradebookCanvasError(404, "progress not found")
    svc = GradebookJobService(mock_client)
    with patch("time.sleep"), pytest.raises(GradebookCanvasError):
        svc.poll_until_done(sample_job)


def test_trigger_rejects_an_envelope_missing_fields(mock_client, sample_courses):
    """If Canvas's export response lacks progress_id, trigger fails loudly instead of polling nothing."""
    mock_client.post_web.return_value = {"attachment_id": "1"}
    with pytest.raises(KeyError):
        GradebookJobService(mock_client).trigger(sample_courses[0])


def test_download_csv_uses_web_session(mock_client, sample_job):
    """The CSV is downloaded through the web session with download_frd=1."""
    svc = GradebookJobService(mock_client)
    data = svc.download_csv(sample_job)

    assert data == b"student_id,grade\n001,A\n"
    mock_client.download_web.assert_called_once_with("files/1001/download?download_frd=1")


# ── GradebookService ─────────────────────────────────────────────────────

def test_export_courses_yields_all_successes(mock_client, sample_courses):
    """Every course that exports is yielded with its CSV bytes."""
    job_svc = GradebookJobService(mock_client)
    with patch("time.sleep"):
        svc = GradebookService(job_svc, max_workers=2)
        exports = list(svc.export_courses(sample_courses))

    assert len(exports) == 2
    assert all(isinstance(e, GradebookExport) for e in exports)
    assert all(e.csv_bytes == b"student_id,grade\n001,A\n" for e in exports)


def test_export_courses_continues_on_error_by_default(mock_client, sample_courses):
    """One failed course doesn't stop the others by default."""
    mock_client.post_web.side_effect = [
        Exception("Canvas 500"),
        {"attachment_id": "1002", "progress_id": "2002", "filename": "Grades-THE.csv"},
    ]
    job_svc = GradebookJobService(mock_client)
    with patch("time.sleep"):
        svc = GradebookService(job_svc, stop_on_error=False, max_workers=1)
        exports = list(svc.export_courses(sample_courses))

    assert len(exports) == 1


def test_export_courses_stops_on_error_when_flag_set(mock_client, sample_courses):
    """With stop_on_error, the first failure is raised."""
    mock_client.post_web.side_effect = Exception("Canvas 500")
    job_svc = GradebookJobService(mock_client)

    with patch("time.sleep"):
        svc = GradebookService(job_svc, stop_on_error=True, max_workers=1)
        with pytest.raises(Exception, match="Canvas 500"):
            list(svc.export_courses(sample_courses))


def test_export_courses_populates_results_for_both_successes_and_failures(mock_client, sample_courses):
    """The results list gets a row for every course, success or failure, with the error text."""
    mock_client.post_web.side_effect = [
        Exception("Canvas 500"),
        {"attachment_id": "1002", "progress_id": "2002", "filename": "Grades-THE.csv"},
    ]
    job_svc = GradebookJobService(mock_client)
    results: list[dict] = []

    with patch("time.sleep"):
        svc = GradebookService(job_svc, stop_on_error=False, max_workers=1)
        list(svc.export_courses(sample_courses, results=results))

    assert len(results) == 2
    succeeded = [r for r in results if r["succeeded"]]
    failed = [r for r in results if not r["succeeded"]]
    assert len(succeeded) == 1
    assert len(failed) == 1
    assert "Canvas 500" in failed[0]["error"]


def test_export_courses_calls_on_progress(mock_client, sample_courses):
    """on_progress is called once per finished course."""
    job_svc = GradebookJobService(mock_client)
    messages: list[str] = []

    with patch("time.sleep"):
        svc = GradebookService(job_svc, max_workers=2)
        list(svc.export_courses(sample_courses, on_progress=messages.append))

    assert len(messages) == 2


def test_export_courses_progress_messages_name_the_course_and_count(mock_client, sample_courses):
    """Each progress line says which course finished, whether it worked, and N/total."""
    mock_client.post_web.side_effect = [
        {"attachment_id": "1001", "progress_id": "2001", "filename": "a.csv"},
        Exception("Canvas 500"),
    ]
    messages: list[str] = []
    with patch("time.sleep"):
        svc = GradebookService(GradebookJobService(mock_client), max_workers=1)
        list(svc.export_courses(sample_courses, on_progress=messages.append))

    assert messages[0] == "BUS-601-OL: exported (1/2)"
    assert messages[1].startswith("THE-101-A: failed (2/2)")
    assert "Canvas 500" in messages[1]


def test_export_courses_with_no_courses_yields_nothing(mock_client):
    """An empty course list finishes immediately without touching Canvas."""
    svc = GradebookService(GradebookJobService(mock_client), max_workers=2)
    assert list(svc.export_courses([])) == []
    mock_client.post_web.assert_not_called()


def test_export_courses_records_a_poll_failure_as_a_course_failure(mock_client, sample_courses):
    """A Canvas export that ends 'failed' marks just that course failed, with Canvas's message."""
    mock_client.get.return_value = {"id": 2001, "workflow_state": "failed", "completion": 0, "message": "no grades"}
    results: list[dict] = []
    with patch("time.sleep"):
        svc = GradebookService(GradebookJobService(mock_client), max_workers=2)
        exports = list(svc.export_courses(sample_courses, results=results))

    assert exports == []
    assert len(results) == 2
    assert all(not r["succeeded"] and "no grades" in r["error"] for r in results)


def test_export_courses_stop_on_error_still_records_the_failure(mock_client, sample_courses):
    """With stop_on_error, the failing course is in results before the error propagates."""
    mock_client.post_web.side_effect = Exception("Canvas 500")
    results: list[dict] = []
    with patch("time.sleep"):
        svc = GradebookService(GradebookJobService(mock_client), stop_on_error=True, max_workers=1)
        with pytest.raises(Exception, match="Canvas 500"):
            list(svc.export_courses(sample_courses, results=results))
    assert results and results[0]["succeeded"] is False


# ── write_archive ──────────────────────────────────────────────────────

def _export(course_id: int, name: str) -> GradebookExport:
    """Build a one-course export with a tiny CSV body, for archive tests."""
    course = Course(id=course_id, name=name, course_code=f"C-{course_id}", account_id=1)
    job = GradebookJobResponse(attachment_id=1, progress_id=1, filename="x.csv")
    return GradebookExport(course=course, job=job, csv_bytes=b"a,b\n1,2\n")


def test_write_archive_with_pyzipper_produces_encrypted_zip(tmp_path):
    """The archive opens with the password and holds each CSV under gradebooks/."""
    import pyzipper

    output = tmp_path / "out" / "gradebooks.zip"
    result = write_archive([_export(1, "Course One")], output, "secretpw")

    assert result.exists()
    with pyzipper.AESZipFile(result) as zf:
        zf.setpassword(b"secretpw")
        names = zf.namelist()
        assert len(names) == 1
        assert names[0].startswith("gradebooks/Course One_1")
        assert zf.read(names[0]) == b"a,b\n1,2\n"


def test_write_archive_keeps_same_named_courses_apart(tmp_path):
    """Two sections with the same course name get separate entries, because the course id is in each filename."""
    import pyzipper

    result = write_archive([_export(1, "Intro"), _export(2, "Intro")], tmp_path / "g.zip", "pw")
    with pyzipper.AESZipFile(result) as zf:
        assert sorted(zf.namelist()) == [
            "gradebooks/Intro_1_gradebook.csv",
            "gradebooks/Intro_2_gradebook.csv",
        ]


def test_write_archive_sanitizes_odd_and_unicode_course_names(tmp_path):
    """Slashes and colons in a course name are replaced; accented letters are kept as-is."""
    import pyzipper

    result = write_archive([_export(5, "Théologie: Fall/Spring")], tmp_path / "g.zip", "pw")
    with pyzipper.AESZipFile(result) as zf:
        assert zf.namelist() == ["gradebooks/Théologie_ Fall_Spring_5_gradebook.csv"]


def test_write_archive_cannot_be_read_with_the_wrong_password(tmp_path):
    """The archive really is encrypted: the wrong password fails to read the CSV."""
    import pyzipper

    result = write_archive([_export(1, "Course One")], tmp_path / "g.zip", "right")
    with pyzipper.AESZipFile(result) as zf:
        zf.setpassword(b"wrong")
        with pytest.raises(RuntimeError):
            zf.read(zf.namelist()[0])


def test_write_archive_creates_missing_parent_dirs_and_returns_absolute_path(tmp_path):
    """The output folder is created if needed and the returned path is absolute."""
    result = write_archive([_export(1, "A")], tmp_path / "a" / "b" / "g.zip", "pw")
    assert result.is_absolute()
    assert result.exists()


def test_write_archive_falls_back_to_plain_zip_without_pyzipper(tmp_path, monkeypatch):
    """Without pyzipper, a plain (unencrypted) zip is written instead."""
    import zipfile
    from tools.gradebook_export import service as service_module

    monkeypatch.setattr(service_module, "_HAS_PYZIPPER", False)

    output = tmp_path / "gradebooks.zip"
    result = write_archive([_export(1, "Course One")], output, "secretpw")

    assert result.exists()
    with zipfile.ZipFile(result) as zf:
        names = zf.namelist()
        assert len(names) == 1
        assert zf.read(names[0]) == b"a,b\n1,2\n"
