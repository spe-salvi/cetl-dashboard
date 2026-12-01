"""Unit tests for gk_student_activity domain models."""

from __future__ import annotations

from tools.gk_student_activity.models import Course, Enrollment, Student


class TestCourse:
    def test_from_api(self):
        """Ids become strings; a missing SIS id or name becomes ''."""
        c = Course.from_api({"id": 7, "sis_course_id": None})
        assert (c.course_id, c.sis_course_id, c.course_name) == ("7", "", "")


class TestEnrollment:
    def test_from_api_many_keeps_last_activity(self):
        """last_activity_at is carried through; an empty string is treated as no activity."""
        result = Enrollment.from_api_many([
            {"user_id": 1, "course_id": 10, "enrollment_state": "active", "last_activity_at": "2027-01-15T12:00:00Z"},
            {"user_id": 2, "course_id": 10, "enrollment_state": "invited", "last_activity_at": ""},
            {"user_id": 3, "course_id": 10},
        ])
        assert [e.last_activity_at for e in result] == ["2027-01-15T12:00:00Z", None, None]
        assert result[2].enrollment_state == "active"

    def test_from_api_many_skips_incomplete_records(self):
        """Records missing a user or course id are skipped."""
        assert Enrollment.from_api_many([{"user_id": 1}, {"course_id": 10}]) == []

    def test_is_active(self):
        """Only enrollment_state 'inactive' counts as inactive; 'invited' students are kept."""
        assert Enrollment("1", "10", "invited", None).is_active
        assert not Enrollment("1", "10", "inactive", None).is_active


class TestStudent:
    def test_falls_back_to_name(self):
        """With no sortable_name, the display name is used."""
        s = Student.from_api({"id": 5, "name": "Jane Doe", "email": "j@x.com"})
        assert (s.user_id, s.sortable_name, s.sis_user_id, s.email) == ("5", "Jane Doe", None, "j@x.com")
