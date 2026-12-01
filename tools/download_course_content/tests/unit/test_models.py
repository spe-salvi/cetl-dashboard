"""Unit tests for download_course_content's dataclasses."""

from pathlib import Path

from tools.download_course_content.models import Course, ExportResult


def test_course_fields():
    """Course keeps the id, name and code it was built with."""
    course = Course(id=1, name="Intro to Theology", course_code="THE-101")
    assert course.id == 1
    assert course.name == "Intro to Theology"
    assert course.course_code == "THE-101"


def test_export_result_succeeded_when_path_set():
    """A result with a downloaded file counts as succeeded."""
    course = Course(id=1, name="X", course_code="X")
    result = ExportResult(course=course, path=Path("file.imscc"))
    assert result.succeeded
    assert result.error is None


def test_export_result_not_succeeded_when_path_none():
    """A result with no file counts as failed and keeps its error."""
    course = Course(id=1, name="X", course_code="X")
    result = ExportResult(course=course, path=None, error="boom")
    assert not result.succeeded
    assert result.error == "boom"
