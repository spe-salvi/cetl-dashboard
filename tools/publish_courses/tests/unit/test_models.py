"""Unit tests for publish_courses domain models."""

from __future__ import annotations

from tools.publish_courses.models import Action, CourseOutcome, Modality, OutcomeStatus, RunSummary


class TestCourseOutcome:
    def test_to_row_shape(self):
        """to_row turns enums into plain strings and keeps the fields."""
        outcome = CourseOutcome(
            course_id=1, sis_course_id="202610-PHL-212-OL-C", name="Ethics",
            previous_state="unpublished", action=Action.PUBLISH,
            status=OutcomeStatus.SUCCESS, detail="",
        )
        row = outcome.to_row()
        assert row["course_id"] == 1
        assert row["sis_course_id"] == "202610-PHL-212-OL-C"
        assert row["action"] == "publish"
        assert row["status"] == "success"
        assert "timestamp" in row

    def test_to_row_none_sis_course_id_becomes_empty_string(self):
        """A missing SIS id becomes an empty string in the row."""
        outcome = CourseOutcome(
            course_id=1, sis_course_id=None, name="Sandbox",
            previous_state="unpublished", action=Action.PUBLISH,
            status=OutcomeStatus.SKIPPED, detail="no enrollments",
        )
        assert outcome.to_row()["sis_course_id"] == ""


class TestRunSummary:
    def test_counts_tallies_by_status(self):
        """counts tallies outcomes by status."""
        summary = RunSummary(
            term_id=1, term_name="Fall 2026", action=Action.PUBLISH,
            modality_filter=Modality.ALL, dry_run=False,
        )
        summary.outcomes = [
            CourseOutcome(1, None, "A", "unpublished", Action.PUBLISH, OutcomeStatus.SUCCESS),
            CourseOutcome(2, None, "B", "unpublished", Action.PUBLISH, OutcomeStatus.SUCCESS),
            CourseOutcome(3, None, "C", "unpublished", Action.PUBLISH, OutcomeStatus.SKIPPED),
        ]
        assert summary.counts == {"success": 2, "skipped": 1}

    def test_counts_empty_when_no_outcomes(self):
        """counts is empty when there are no outcomes."""
        summary = RunSummary(
            term_id=1, term_name="Fall 2026", action=Action.PUBLISH,
            modality_filter=Modality.ALL, dry_run=False,
        )
        assert summary.counts == {}
