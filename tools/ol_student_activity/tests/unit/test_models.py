"""Unit tests for ol_student_activity domain models."""

from __future__ import annotations

from tools.ol_student_activity.models import (
    Activity, AssignmentGroup, Course, Enrollment, Student, SubmissionStats, Summary,
)


class TestCourseLevel:
    def test_undergrad_course_number(self):
        """A 100-level course number is undergrad."""
        c = Course.from_api({"id": 1, "sis_course_id": "202530-THE-101-OL-A", "name": "Intro"})
        assert c.level == "undergrad"

    def test_grad_course_number(self):
        """A 500+ course number is grad."""
        c = Course.from_api({"id": 1, "sis_course_id": "202530-THE-501-OL-A", "name": "Grad Seminar"})
        assert c.level == "grad"

    def test_boundary_500_is_grad(self):
        """Exactly 500 counts as grad."""
        c = Course.from_api({"id": 1, "sis_course_id": "202530-THE-500-OL-A", "name": "Boundary"})
        assert c.level == "grad"

    def test_boundary_499_is_undergrad(self):
        """499 is still undergrad."""
        c = Course.from_api({"id": 1, "sis_course_id": "202530-THE-499-OL-A", "name": "Boundary"})
        assert c.level == "undergrad"

    def test_malformed_sis_id_defaults_undergrad(self):
        """A SIS id without a numeric third segment defaults to undergrad."""
        c = Course.from_api({"id": 1, "sis_course_id": "not-a-real-id", "name": "Weird"})
        assert c.level == "undergrad"

    def test_missing_sis_id_defaults_undergrad(self):
        """No SIS id at all defaults to undergrad."""
        c = Course.from_api({"id": 1, "sis_course_id": None, "name": "No SIS"})
        assert c.level == "undergrad"


class TestEnrollmentFromApiMany:
    def test_multiple_courses_per_student_all_kept(self):
        """Regression test: the reference tool previously used a dict comprehension keyed by
        user_id here, which silently dropped every enrollment but a student's last one."""
        raw = [
            {"user_id": 1, "course_id": 10, "enrollment_state": "active", "grades": {"current_score": 90}},
            {"user_id": 1, "course_id": 11, "enrollment_state": "active", "grades": {"current_score": 70}},
        ]
        enrollments = Enrollment.from_api_many(raw)
        assert len(enrollments) == 2
        assert {e.course_id for e in enrollments} == {"10", "11"}

    def test_skips_incomplete_records(self):
        """Records missing user_id or course_id are skipped."""
        raw = [
            {"user_id": 1, "course_id": None, "enrollment_state": "active"},
            {"user_id": None, "course_id": 10, "enrollment_state": "active"},
            {"user_id": 2, "course_id": 10, "enrollment_state": "active"},
        ]
        enrollments = Enrollment.from_api_many(raw)
        assert len(enrollments) == 1
        assert enrollments[0].user_id == "2"

    def test_is_active_false_for_inactive_state(self):
        """enrollment_state 'inactive' is not active."""
        e = Enrollment(user_id="1", course_id="10", current_score=None, enrollment_state="inactive")
        assert e.is_active is False

    def test_is_active_true_for_active_state(self):
        """enrollment_state 'active' is active."""
        e = Enrollment(user_id="1", course_id="10", current_score=None, enrollment_state="active")
        assert e.is_active is True


class TestStudentFromApi:
    def test_falls_back_to_name_when_no_sortable_name(self):
        """Without sortable_name the plain name is used."""
        s = Student.from_api({"id": 1, "name": "Doe, Jane", "sis_user_id": "j1", "email": "j@x.com"})
        assert s.sortable_name == "Doe, Jane"


class TestAssignmentGroupValidIds:
    def test_zero_weight_group_excludes_all(self):
        """A 0%-weight group contributes no countable assignments."""
        g = AssignmentGroup.from_api({
            "id": 1, "group_weight": 0,
            "assignments": [{"id": 100, "points_possible": 10}],
        })
        assert g.valid_assignment_ids == set()

    def test_zero_point_assignment_excluded(self):
        """Zero-point assignments never count toward missing/late."""
        g = AssignmentGroup.from_api({
            "id": 1, "group_weight": 20,
            "assignments": [{"id": 100, "points_possible": 0}, {"id": 101, "points_possible": 10}],
        })
        assert g.valid_assignment_ids == {"101"}

    def test_valid_ids_for_course_unions_groups(self):
        """A course's valid ids are the union across its groups."""
        g1 = AssignmentGroup.from_api({"id": 1, "group_weight": 10, "assignments": [{"id": 1, "points_possible": 5}]})
        g2 = AssignmentGroup.from_api({"id": 2, "group_weight": 10, "assignments": [{"id": 2, "points_possible": 5}]})
        assert AssignmentGroup.valid_ids_for_course([g1, g2]) == {"1", "2"}


class TestSubmissionStatsEmpty:
    def test_empty_has_zero_counts(self):
        """SubmissionStats.empty has zero missing and late."""
        s = SubmissionStats.empty("1", "10")
        assert s.missing == 0
        assert s.late == 0


class TestSummaryFromApiMany:
    def test_skips_missing_id(self):
        """Summary rows without a student id are skipped."""
        raw = [{"id": None}, {"id": 5, "page_views": 3, "participations": 1}]
        summaries = Summary.from_api_many(raw, "10")
        assert len(summaries) == 1
        assert summaries[0].page_views == 3


class TestActivityFromApi:
    def test_takes_max_pageview_not_last_key(self):
        """Regression test: the reference tool previously took the last dict key/list item,
        assuming chronological order — an assumption Canvas doesn't guarantee. Uses max() now."""
        raw = {
            "page_views": {"2026-01-01": 3, "2026-03-15": 1, "2026-02-01": 2},
            "participations": [],
        }
        a = Activity.from_api(raw, "1", "10")
        assert a.last_pageview == "2026-03-15"

    def test_takes_max_participation_timestamp(self):
        """The latest participation wins regardless of list order."""
        raw = {
            "page_views": {},
            "participations": [
                {"created_at": "2026-01-05T00:00:00Z"},
                {"created_at": "2026-03-01T00:00:00Z"},
                {"created_at": "2026-02-01T00:00:00Z"},
            ],
        }
        a = Activity.from_api(raw, "1", "10")
        assert a.last_participation == "2026-03-01T00:00:00Z"

    def test_empty_inputs_yield_none(self):
        """No page views or participations gives None for both."""
        a = Activity.from_api({"page_views": {}, "participations": []}, "1", "10")
        assert a.last_pageview is None
        assert a.last_participation is None

    def test_empty_classmethod(self):
        """Activity.empty has None for both timestamps."""
        a = Activity.empty("1", "10")
        assert a.last_pageview is None
        assert a.last_participation is None
