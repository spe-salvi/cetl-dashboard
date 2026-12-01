"""Unit tests for delete_inactive's filtering/rollback-row logic (models.py) — the deletion safety guards."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tools.delete_inactive.models import (
    ROLE_MAP,
    EnrollmentOutcome,
    build_targeted_enrollment,
    can_rollback,
    filter_targetable,
    is_before_cutoff,
    is_target_enrollment,
)


def _enrollment(**overrides):
    """A raw Canvas enrollment dict that passes every filter unless overridden."""
    base = {
        "id": 1, "user_id": 10, "course_id": 100, "type": "StudentEnrollment",
        "enrollment_state": "inactive", "sis_user_id": "S123", "sis_section_id": "SEC1",
    }
    base.update(overrides)
    return base


def _course(**overrides):
    """A raw Canvas course dict."""
    base = {"id": 100, "name": "History 101", "sis_course_id": "202650-HST-105-OL-1A"}
    base.update(overrides)
    return base


class TestIsTargetEnrollment:
    def test_inactive_is_targeted(self):
        """An inactive enrollment meets the deletion criterion."""
        assert is_target_enrollment(_enrollment()) is True

    def test_active_is_not_targeted(self):
        """An active enrollment is never a deletion target."""
        assert is_target_enrollment(_enrollment(enrollment_state="active")) is False

    @pytest.mark.parametrize("state", ["completed", "invited", "deleted", "rejected", "INACTIVE"])
    def test_other_states_are_not_targeted(self, state):
        """Only the exact state 'inactive' is targeted — not concluded, invited, or differently-cased values."""
        assert is_target_enrollment(_enrollment(enrollment_state=state)) is False

    def test_missing_state_is_not_targeted(self):
        """An enrollment with no enrollment_state field is not targeted."""
        e = _enrollment()
        del e["enrollment_state"]
        assert is_target_enrollment(e) is False


class TestCanRollback:
    def test_both_ids_present(self):
        """With SIS user and section IDs, a rollback row can be built."""
        assert can_rollback(_enrollment()) is True

    def test_missing_sis_user_id(self):
        """No SIS user ID means no rollback row is possible."""
        assert can_rollback(_enrollment(sis_user_id=None)) is False

    def test_missing_sis_section_id(self):
        """No SIS section ID means no rollback row is possible."""
        assert can_rollback(_enrollment(sis_section_id=None)) is False

    def test_missing_both(self):
        """Missing both SIS IDs means no rollback row is possible."""
        assert can_rollback(_enrollment(sis_user_id=None, sis_section_id=None)) is False

    def test_empty_string_ids_cannot_roll_back(self):
        """Empty-string SIS IDs are treated the same as missing ones."""
        assert can_rollback(_enrollment(sis_user_id="", sis_section_id="SEC1")) is False
        assert can_rollback(_enrollment(sis_user_id="S1", sis_section_id="")) is False

    def test_absent_keys_cannot_roll_back(self):
        """An enrollment dict with no SIS keys at all cannot be rolled back."""
        e = _enrollment()
        del e["sis_user_id"], e["sis_section_id"]
        assert can_rollback(e) is False


class TestBuildTargetedEnrollment:
    def test_maps_fields_and_role(self):
        """Course and enrollment fields land on the TargetedEnrollment, starting as TARGETED."""
        te = build_targeted_enrollment(_course(), _enrollment(type="TeacherEnrollment"))
        assert te.enrollment_id == 1
        assert te.course_id == 100
        assert te.sis_course_id == "202650-HST-105-OL-1A"
        assert te.sis_role == "teacher"
        assert te.outcome == EnrollmentOutcome.TARGETED

    def test_rollback_row_shape_and_order(self):
        """The rollback row has the SIS-import columns in order, with status 'inactive'."""
        te = build_targeted_enrollment(_course(), _enrollment())
        row = te.rollback_row()
        assert list(row.keys()) == ["user_id", "role", "section_id", "status"]
        assert row == {"user_id": "S123", "role": "student", "section_id": "SEC1", "status": "inactive"}

    def test_unknown_role_falls_back_to_lowercased_type(self):
        """A Canvas type not in ROLE_MAP is lowercased rather than dropped."""
        te = build_targeted_enrollment(_course(), _enrollment(type="SomeCustomEnrollment"))
        assert te.sis_role == "somecustomenrollment"

    @pytest.mark.parametrize("canvas_type,sis_role", list(ROLE_MAP.items()))
    def test_every_standard_role_maps_to_sis_role(self, canvas_type, sis_role):
        """Each built-in Canvas enrollment type maps to its SIS-import role name."""
        te = build_targeted_enrollment(_course(), _enrollment(type=canvas_type))
        assert te.rollback_row()["role"] == sis_role

    def test_course_without_name_uses_empty_string(self):
        """A course dict with no name yields an empty course_name instead of crashing."""
        course = _course()
        del course["name"]
        assert build_targeted_enrollment(course, _enrollment()).course_name == ""


class TestToRow:
    def test_row_has_report_columns(self):
        """An audit row exposes every column the xlsx report and results table use."""
        row = build_targeted_enrollment(_course(), _enrollment()).to_row()
        assert set(row) == {
            "course_id", "sis_course_id", "course_name", "enrollment_id", "user_id",
            "sis_user_id", "sis_section_id", "role", "status", "detail", "timestamp",
        }

    def test_status_and_detail_reflect_outcome(self):
        """A failed deletion's outcome and error detail show up in its row."""
        te = build_targeted_enrollment(_course(), _enrollment())
        te.outcome = EnrollmentOutcome.FAILED
        te.detail = "Canvas said no"
        row = te.to_row()
        assert row["status"] == "failed"
        assert row["detail"] == "Canvas said no"

    def test_missing_sis_course_id_becomes_empty_string(self):
        """A course with no SIS ID renders as '' so the row still validates as a string."""
        row = build_targeted_enrollment(_course(sis_course_id=None), _enrollment()).to_row()
        assert row["sis_course_id"] == ""

    def test_role_is_sis_role_not_canvas_type(self):
        """The row's role column uses the SIS role name, which the rollback CSV reuses."""
        row = build_targeted_enrollment(_course(), _enrollment(type="TaEnrollment")).to_row()
        assert row["role"] == "ta"


class TestIsBeforeCutoff:
    def test_no_cutoff_always_true(self):
        """Without a cutoff, every enrollment passes this check."""
        assert is_before_cutoff(_enrollment(updated_at=None), None) is True

    def test_updated_before_cutoff(self):
        """updated_at strictly before the cutoff passes."""
        e = _enrollment(updated_at="2026-05-01T00:00:00Z")
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is True

    def test_updated_at_or_after_cutoff_is_false(self):
        """updated_at exactly at the cutoff fails — the comparison is strict."""
        e = _enrollment(updated_at="2026-05-12T00:00:00Z")
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is False

    def test_one_second_before_cutoff_passes(self):
        """updated_at one second before the cutoff passes."""
        e = _enrollment(updated_at="2026-05-11T23:59:59Z")
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is True

    def test_null_updated_at_with_cutoff_is_false(self):
        """With a cutoff active, a missing updated_at can't be compared safely, so it is never targeted."""
        e = _enrollment(updated_at=None)
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is False

    def test_empty_updated_at_with_cutoff_is_false(self):
        """An empty-string updated_at is treated as missing."""
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(_enrollment(updated_at=""), cutoff) is False

    def test_offset_aware_string_parses(self):
        """A timestamp with an explicit UTC offset is compared correctly."""
        e = _enrollment(updated_at="2026-05-01T00:00:00-04:00")
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is True

    def test_offset_is_applied_before_comparing(self):
        """20:30 at -04:00 is 00:30 UTC the next day, so it is after a midnight-UTC cutoff."""
        e = _enrollment(updated_at="2026-05-11T20:30:00-04:00")
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        assert is_before_cutoff(e, cutoff) is False


class TestFilterTargetable:
    def test_all_targetable(self):
        """Two clean inactive enrollments are both targeted."""
        course = _course()
        enrollments = [_enrollment(id=1), _enrollment(id=2, user_id=11, sis_user_id="S124")]
        targetable, skipped = filter_targetable(course, enrollments)
        assert len(targetable) == 2
        assert skipped == 0

    def test_empty_input(self):
        """A course with no inactive enrollments yields nothing to target or skip."""
        assert filter_targetable(_course(), []) == ([], 0)

    def test_non_inactive_is_skipped(self):
        """An active enrollment slipping past the API filter is skipped, not deleted."""
        course = _course()
        targetable, skipped = filter_targetable(course, [_enrollment(enrollment_state="active")])
        assert targetable == []
        assert skipped == 1

    def test_missing_sis_ids_is_skipped_not_deleted(self):
        """Core safety guarantee: an enrollment that can't be rolled back is never targeted."""
        course = _course()
        targetable, skipped = filter_targetable(course, [_enrollment(sis_section_id=None)])
        assert targetable == []
        assert skipped == 1

    def test_mixed_batch(self):
        """In a mixed batch only the clean inactive enrollment is targeted."""
        course = _course()
        enrollments = [
            _enrollment(id=1),
            _enrollment(id=2, enrollment_state="active"),
            _enrollment(id=3, sis_user_id=None),
        ]
        targetable, skipped = filter_targetable(course, enrollments)
        assert [te.enrollment_id for te in targetable] == [1]
        assert skipped == 2

    def test_no_cutoff_ignores_updated_at(self):
        """Without a cutoff, a missing updated_at does not block targeting."""
        course = _course()
        targetable, skipped = filter_targetable(course, [_enrollment(updated_at=None)])
        assert len(targetable) == 1
        assert skipped == 0

    def test_cutoff_excludes_enrollments_updated_after_it(self):
        """With a cutoff, only enrollments updated strictly before it are targeted."""
        course = _course()
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        enrollments = [
            _enrollment(id=1, updated_at="2026-05-01T00:00:00Z"),
            _enrollment(id=2, updated_at="2026-06-01T00:00:00Z"),
            _enrollment(id=3, updated_at=None),
        ]
        targetable, skipped = filter_targetable(course, enrollments, cutoff)
        assert [te.enrollment_id for te in targetable] == [1]
        assert skipped == 2

    def test_cutoff_does_not_rescue_unrollbackable_enrollment(self):
        """An old enrollment with missing SIS IDs is still skipped even when it passes the cutoff."""
        cutoff = datetime(2026, 5, 12, tzinfo=timezone.utc)
        e = _enrollment(sis_user_id=None, updated_at="2020-01-01T00:00:00Z")
        assert filter_targetable(_course(), [e], cutoff) == ([], 1)

    def test_targets_keep_input_order_and_course(self):
        """Targeted enrollments come back in input order, each tagged with the course it was found in."""
        course = _course(id=555, name="Bio")
        enrollments = [_enrollment(id=9), _enrollment(id=3), _enrollment(id=7)]
        targetable, _ = filter_targetable(course, enrollments)
        assert [te.enrollment_id for te in targetable] == [9, 3, 7]
        assert {te.course_id for te in targetable} == {555}
