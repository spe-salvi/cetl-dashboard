"""Unit tests for gradebook_export's models."""

from __future__ import annotations

from tools.gradebook_export.models import (
    Course,
    GradebookJobResponse,
    Progress,
    ProgressState,
    WorkflowState,
)


def test_course_from_api():
    """A course payload parses string ids, the term id and the workflow state."""
    course = Course.from_api({
        "id": "101", "name": "Business Ethics", "course_code": "BUS-601",
        "account_id": 1, "workflow_state": "available",
        "enrollment_term_id": 118,
    })
    assert course.id == 101
    assert course.term_id == 118
    assert course.workflow_state == WorkflowState.AVAILABLE


def test_course_safe_name_strips_illegal_chars():
    """Filename-illegal characters in a course name are replaced with underscores."""
    course = Course(id=1, name='Intro: "Ethics"/Ch1', course_code="X", account_id=1)
    assert course.safe_name == 'Intro_ _Ethics__Ch1'


def test_gradebook_job_response_from_api():
    """The export-start envelope parses string ids to ints."""
    job = GradebookJobResponse.from_api({
        "attachment_id": "1001", "progress_id": "2001", "filename": "grades.csv",
    })
    assert job.attachment_id == 1001
    assert job.progress_id == 2001
    assert job.filename == "grades.csv"


def test_progress_is_terminal_and_succeeded():
    """completed and failed are terminal; only completed counts as success."""
    completed = Progress.from_api({"id": 1, "workflow_state": "completed", "completion": 100})
    assert completed.is_terminal is True
    assert completed.succeeded is True

    running = Progress.from_api({"id": 1, "workflow_state": "running", "completion": 40})
    assert running.is_terminal is False
    assert running.succeeded is False

    failed = Progress.from_api({"id": 1, "workflow_state": "failed", "completion": 0})
    assert failed.is_terminal is True
    assert failed.succeeded is False


def test_course_from_api_parses_utc_dates_and_tolerates_missing_fields():
    """Canvas 'Z' timestamps parse, and a bare {id} payload gets empty/default values."""
    course = Course.from_api({"id": 5, "start_at": "2026-08-24T04:00:00Z", "end_at": None})
    assert course.start_at.isoformat() == "2026-08-24T04:00:00"
    assert course.end_at is None
    assert (course.name, course.course_code, course.account_id) == ("", "", 0)
    assert course.workflow_state == WorkflowState.AVAILABLE
    assert course.term_id is None


def test_course_safe_name_keeps_unicode_and_trims_spaces():
    """Accented letters survive; only filesystem-illegal characters are replaced."""
    course = Course(id=1, name="  Théologie | Año ", course_code="X", account_id=1)
    assert course.safe_name == "Théologie _ Año"


def test_progress_from_api_defaults():
    """A missing state is 'queued' and a null completion is 0."""
    progress = Progress.from_api({"id": "3", "completion": None})
    assert progress.id == 3
    assert progress.workflow_state == ProgressState.QUEUED
    assert progress.completion == 0.0


def test_progress_state_value_formats_as_plain_string():
    """ProgressState.value formats as the plain word (e.g. 'failed'), unlike str() of the enum."""
    # Regression guard for the documented historical fix: a `class Foo(str,
    # Enum)` member must be interpolated via `.value`, not directly, or an
    # f-string renders "ProgressState.FAILED" instead of "failed".
    state = ProgressState.FAILED
    assert f"{state.value}" == "failed"
    assert f"{state.value}" != str(state)
