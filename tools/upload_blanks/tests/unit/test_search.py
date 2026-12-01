"""Unit tests for upload_blanks' pure fuzzy ranking (no Canvas involved)."""

from __future__ import annotations

from tools.upload_blanks import search


def _course(id, sis, code, name, term_start="2026-08-24"):
    """A course dict in the picker's shape."""
    return {"id": id, "sis_course_id": sis, "course_code": code, "name": name, "term_start": term_start}


class TestCourseCodeVariant:
    def test_inserts_hyphen_between_letters_and_digits(self):
        """'HST106' and 'HST 106' both become 'HST-106'."""
        assert search.course_code_variant("HST106") == "HST-106"
        assert search.course_code_variant("HST 106") == "HST-106"

    def test_leaves_a_correct_code_alone(self):
        """An already-hyphenated code is unchanged."""
        assert search.course_code_variant("HST-106") == "HST-106"


class TestRankCourses:
    def test_exact_sis_id_wins(self):
        """An exact SIS ID match is picked even among several results."""
        a = _course(1, "202610-HST-106-A", "HST-106", "World History A")
        b = _course(2, "202610-HST-106-B", "HST-106", "World History B")
        r = search.rank_courses("202610-hst-106-b", [a, b])
        assert r["match"] == b

    def test_single_result_is_the_match(self):
        """One result is picked automatically."""
        a = _course(1, "X", "HST-106", "World History")
        assert search.rank_courses("world", [a])["match"] == a

    def test_ties_sorted_newest_term_first(self):
        """Equally good sections come newest term first, with no automatic pick."""
        old = _course(1, "202510-HST-106-A", "HST-106", "World History", term_start="2025-08-24")
        new = _course(2, "202610-HST-106-A", "HST-106", "World History", term_start="2026-08-24")
        r = search.rank_courses("World History", [old, new])
        assert r["match"] is None
        assert [c["id"] for c in r["options"]] == [2, 1]

    def test_null_fields_do_not_crash(self):
        """Canvas can null the SIS ID, code and term start."""
        c = {"id": 1, "sis_course_id": None, "course_code": None, "name": "Sandbox", "term_start": None}
        d = {"id": 2, "sis_course_id": None, "course_code": None, "name": None, "term_start": None}
        assert len(search.rank_courses("sandbox", [c, d])["options"]) == 2


class TestRankAssignments:
    ASSIGNMENTS = [{"id": 5, "name": "Quiz 1"}, {"id": 6, "name": "Quiz 3"},
                   {"id": 7, "name": "Complete Midterm II - Requires LockDown"}]

    def test_blank_query_lists_everything_in_order(self):
        """No query returns every assignment, unranked."""
        r = search.rank_assignments("", self.ASSIGNMENTS)
        assert r["match"] is None and [a["id"] for a in r["options"]] == [5, 6, 7]

    def test_partial_word_finds_long_name(self):
        """'midterm' finds the long midterm title and picks it."""
        assert search.rank_assignments("midterm", self.ASSIGNMENTS)["match"]["id"] == 7

    def test_closer_name_ranks_first(self):
        """'quiz 3' ranks Quiz 3 above Quiz 1."""
        r = search.rank_assignments("quiz 3", self.ASSIGNMENTS)
        assert r["options"][0]["id"] == 6

    def test_exact_id_is_the_match(self):
        """Typing an assignment's Canvas ID picks it."""
        assert search.rank_assignments("5", self.ASSIGNMENTS)["match"]["id"] == 5

    def test_nothing_close_returns_no_options(self):
        """A query unlike any name returns nothing."""
        assert search.rank_assignments("zzzzqqq", self.ASSIGNMENTS)["options"] == []


class TestRankStudents:
    STUDENTS = [
        {"id": 1, "name": "Ann Able", "sortable_name": "Able, Ann", "sis_user_id": "S1", "login_id": "aable"},
        {"id": 2, "name": "Bob Brown", "sortable_name": "Brown, Bob", "sis_user_id": "S2", "login_id": "bbrown"},
    ]

    def test_blank_query_sorts_by_sortable_name(self):
        """No query lists students alphabetically by last name."""
        assert [s["id"] for s in search.rank_students(None, self.STUDENTS[::-1])["options"]] == [1, 2]

    def test_exact_sis_id_login_or_name_picks_one(self):
        """An exact SIS ID, login or full name picks that student."""
        assert search.rank_students("s2", self.STUDENTS)["match"]["id"] == 2
        assert search.rank_students("AABLE", self.STUDENTS)["match"]["id"] == 1
        assert search.rank_students("bob brown", self.STUDENTS)["match"]["id"] == 2

    def test_typo_still_finds_student(self):
        """A misspelled name still finds the student."""
        assert search.rank_students("Bob Browm", self.STUDENTS)["options"][0]["id"] == 2


def test_options_are_capped():
    """No search returns more than MAX_OPTIONS options."""
    many = [{"id": i, "name": f"Quiz {i}"} for i in range(80)]
    assert len(search.rank_assignments("", many)["options"]) == search.MAX_OPTIONS
