"""Unit tests for canvas_tab_auditor's domain models."""

from __future__ import annotations

from tools.canvas_tab_auditor.models import AuditResult, AuditStats, CourseInfo, ToolStatus


class TestAuditResultToRow:
    def test_flattens_course_fields(self):
        """to_row flattens the course and status into one flat dict."""
        result = AuditResult(
            course=CourseInfo(1, "S1", "Course A", "C101"),
            status=ToolStatus.ENABLED,
        )
        row = result.to_row()
        assert row == {
            "course_id": 1, "sis_id": "S1", "course_code": "C101",
            "course_name": "Course A", "status": "Yes", "error": None,
        }

    def test_error_status_carries_message(self):
        """An ERROR result keeps its message in the row's error field."""
        result = AuditResult(
            course=CourseInfo(1, "S1", "A", "A1"),
            status=ToolStatus.ERROR,
            error="Failed to check tabs for course 1",
        )
        row = result.to_row()
        assert row["status"] == "Error"
        assert row["error"] == "Failed to check tabs for course 1"


class TestAuditStats:
    def test_from_results_counts_each_status(self):
        """from_results counts enabled, disabled, and errored courses."""
        results = [
            AuditResult(CourseInfo(1, "S1", "A", "A1"), ToolStatus.ENABLED),
            AuditResult(CourseInfo(2, "S2", "B", "B1"), ToolStatus.ENABLED),
            AuditResult(CourseInfo(3, "S3", "C", "C1"), ToolStatus.DISABLED),
            AuditResult(CourseInfo(4, "S4", "D", "D1"), ToolStatus.ERROR, error="boom"),
        ]
        stats = AuditStats.from_results(results)
        assert stats.total_courses == 4
        assert stats.courses_enabled == 2
        assert stats.courses_disabled == 1
        assert stats.errors == 1

    def test_success_rate_excludes_errors(self):
        """Errored courses lower the success rate."""
        results = [
            AuditResult(CourseInfo(1, "S1", "A", "A1"), ToolStatus.ENABLED),
            AuditResult(CourseInfo(2, "S2", "B", "B1"), ToolStatus.ERROR, error="x"),
        ]
        stats = AuditStats.from_results(results)
        assert stats.success_rate == 50.0

    def test_success_rate_zero_courses_is_zero_not_error(self):
        """With no courses the success rate is 0, not a divide-by-zero."""
        stats = AuditStats()
        assert stats.success_rate == 0.0

    def test_success_rate_no_errors_is_100(self):
        """A run with no errors has a 100% success rate."""
        results = [AuditResult(CourseInfo(1, "S1", "A", "A1"), ToolStatus.ENABLED)]
        stats = AuditStats.from_results(results)
        assert stats.success_rate == 100.0

    def test_empty_results_list(self):
        """An empty result list gives zero counts."""
        stats = AuditStats.from_results([])
        assert stats.total_courses == 0
        assert stats.success_rate == 0.0
