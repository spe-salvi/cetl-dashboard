"""Unit tests for split_tests: spotting the quiz copies that make up a student's split test."""

from __future__ import annotations

import pytest

from tools.accommodations_audit.models.canvas import Course, QuizAssignment, StudentOverride
from tools.accommodations_audit.split_tests import (
    MATCH,
    POSSIBLE,
    assigned_only_to,
    catalog_entry,
    find_split_quizzes,
    has_part_marker,
)

COURSE = Course(course_id=10, name="Ethics", course_code="PHL 212",
                sis_course_id="202610-PHL-212-OL-C", enrollment_term_id=5)


def _quiz(title, *, student_only=(), quiz_id=1):
    """A catalog entry with the given title (and SIS IDs it's assigned to alone)."""
    return {"course_id": 10, "sis_course_id": "202610-PHL-212-OL-C", "course_name": "Ethics",
            "quiz_id": quiz_id, "engine": "new", "title": title,
            "student_only_sis_ids": list(student_only)}


def _find(*quizzes, first="Joe", last="Smith", sis="S1"):
    """Run the matcher for Joe Smith (S1) over the given catalog entries."""
    return find_split_quizzes(first_name=first, last_name=last, student_sis_id=sis, quizzes=quizzes)


class TestPartMarker:
    """has_part_marker: the ways instructors write which part a copy is."""

    @pytest.mark.parametrize("title", [
        "Midterm Exam - Joe Smith (Part 1)", "Midterm part 2", "Final Pt. 1", "Final pt2",
        "Exam Part II", "Exam - Day 2", "Exam 1 of 2", "Exam (2/2)", "Exam first half",
        "Exam 2nd half", "Exam Section 1",
    ])
    def test_recognised(self, title):
        """Each common way of naming a part counts."""
        assert has_part_marker(title)

    @pytest.mark.parametrize("title", ["Midterm Exam", "Chapter 12 Quiz", "Partial fractions quiz", "", None])
    def test_not_a_part(self, title):
        """Plain titles, and words that merely start with 'part', don't."""
        assert not has_part_marker(title)


class TestFindSplitQuizzes:
    """find_split_quizzes: grading each quiz as a match, a possible match, or nothing."""

    def test_full_convention_is_a_match(self):
        """Original name + student's full name + part → match."""
        [c] = _find(_quiz("Midterm Exam - Joe Smith (Part 1)"))
        assert c.confidence == MATCH

    def test_name_order_and_case_dont_matter(self):
        """'SMITH, JOE pt 2' still names the student and a part."""
        [c] = _find(_quiz("Midterm - SMITH, JOE pt 2"))
        assert c.confidence == MATCH

    def test_accents_and_hyphens_are_folded(self):
        """A hyphenated, accented surname matches the plain spelling in the title, and vice versa."""
        [c] = _find(_quiz("Final - José García-López Part 1"), first="Jose", last="Garcia-Lopez")
        assert c.confidence == MATCH

    def test_assigned_only_to_student_with_part_is_a_match(self):
        """A copy assigned to the student alone and titled as a part matches without the name."""
        [c] = _find(_quiz("Midterm A - Part 1", student_only=["S1"]))
        assert c.confidence == MATCH

    def test_assigned_only_to_student_without_part_is_possible(self):
        """An exception: assigned to the student alone, titled some other way."""
        [c] = _find(_quiz("Midterm accommodation copy", student_only=["S1"]))
        assert c.confidence == POSSIBLE
        assert "Assigned only to this student" in c.reason

    def test_last_name_and_part_is_possible(self):
        """The last name and a part, without the first name, needs a look."""
        [c] = _find(_quiz("Midterm (Smith) Part 2"))
        assert c.confidence == POSSIBLE

    def test_full_name_without_part_is_possible(self):
        """The student's name but no part: maybe a make-up, maybe a split copy."""
        [c] = _find(_quiz("Midterm - Joe Smith"))
        assert c.confidence == POSSIBLE

    def test_unrelated_quizzes_are_ignored(self):
        """Ordinary quizzes, another student's copies, and part-only titles aren't candidates."""
        assert _find(
            _quiz("Midterm Exam"), _quiz("Midterm - Ann Lee Part 1"), _quiz("Midterm Part 1"),
            _quiz("Midterm copy", student_only=["S9"]),
        ) == []

    def test_name_must_be_a_whole_word(self):
        """'Smithson' isn't Smith."""
        assert _find(_quiz("Midterm - Joe Smithson Part 1")) == []

    def test_missing_names_dont_crash(self):
        """With no names on file only the assigned-only signal can match."""
        found = find_split_quizzes(first_name=None, last_name=None, student_sis_id="S1",
                                   quizzes=[_quiz("Midterm Part 1"), _quiz("Copy", student_only=["S1"])])
        assert [c.confidence for c in found] == [POSSIBLE]


def _assignment(*, only_visible=True, overrides=(), other=0):
    """A QuizAssignment with the given visibility and student overrides."""
    return QuizAssignment(
        course_id=10, assignment_id=500, quiz_id=77, engine="classic", title="Midterm - Part 1",
        due_at=None, unlock_at=None, lock_at=None, only_visible_to_overrides=only_visible,
        overrides=tuple(StudentOverride(override_id=i, student_ids=tuple(ids), due_at=None,
                                        unlock_at=None, lock_at=None)
                        for i, ids in enumerate(overrides)),
        other_override_count=other,
    )


class TestAssignedOnlyTo:
    """assigned_only_to: when a quiz belongs to exactly one student."""

    def test_one_student_only(self):
        """Hidden from Everyone, one override naming one student → that student."""
        assert assigned_only_to(_assignment(overrides=[[42]])) == {42}

    def test_visible_to_everyone_is_not_exclusive(self):
        """An extension on a quiz everyone takes doesn't make it the student's own quiz."""
        assert assigned_only_to(_assignment(only_visible=False, overrides=[[42]])) == frozenset()

    def test_section_override_means_others_see_it(self):
        """A section override alongside the student's means it isn't theirs alone."""
        assert assigned_only_to(_assignment(overrides=[[42]], other=1)) == frozenset()

    def test_two_students_is_not_exclusive(self):
        """Two named students → not a single student's copy."""
        assert assigned_only_to(_assignment(overrides=[[42], [43]])) == frozenset()


def test_catalog_entry_carries_course_and_student_only_ids():
    """catalog_entry flattens a QuizAssignment with its course's SIS ID and the exclusive student."""
    entry = catalog_entry(_assignment(overrides=[[42]]), course=COURSE, student_only_sis_ids=["S1", "S1"])
    assert entry == {
        "course_id": 10, "sis_course_id": "202610-PHL-212-OL-C", "course_name": "Ethics",
        "quiz_id": 77, "engine": "classic", "title": "Midterm - Part 1",
        "student_only_sis_ids": ["S1"],
    }
