"""Tests for the Catechism Assessment rules (plain dicts, no Canvas)."""

from __future__ import annotations

import pytest

from tools.catechism_assessment.checks import (
    add_date_issues,
    add_peer_issues,
    blueprint_issues,
    campus_of,
    course_number,
    describe_dates,
    exam_dates,
    exam_number,
    expected_dates,
    expected_exam,
    format_local,
    group_exams,
    is_gk,
    section_issues,
    section_number,
)

# Fall 2026 as entered on the form: Gaming's Exam 2 closes four days later.
DATES = {
    "main": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
             "exam2": {"open": "2026-11-08", "close": "2026-11-14"}},
    "gaming": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-18"}},
}
EXPECTED = expected_dates(DATES)


def quiz(n=1, *, unlock="2026-09-06T04:00:00Z", due="2026-09-13T03:59:59Z", lock="2026-09-13T03:59:59Z",
         published=True, locked=True, child=True, qid=None, course="101", time_limit=25, attempts=1):
    """A Canvas quiz payload for CCC exam `n`."""
    return {
        "id": qid or 100 + n, "title": f"THE-{course} CCC Assessment Exam {n}",
        "unlock_at": unlock, "due_at": due, "lock_at": lock, "published": published,
        "restricted_by_master_course": locked, "is_master_course_child_content": child,
        "time_limit": time_limit, "allowed_attempts": attempts, "question_count": 50,
        "points_possible": 50.0, "show_correct_answers": False, "hide_results": "always",
    }


EXAM2 = dict(unlock="2026-11-08T05:00:00Z", due="2026-11-15T04:59:59Z", lock="2026-11-15T04:59:59Z")


def both_exams(**kw):
    """Exam 1 and Exam 2 quizzes with Fall 2026 dates."""
    return [quiz(1, **kw), quiz(2, **{**EXAM2, **kw})]


class TestReaders:
    @pytest.mark.parametrize("title,expected", [
        ("THE-101 CCC Assessment Exam 1", 1),
        ("THE-110 CCC Assessment Exam 2", 2),
        ("the-115 ccc assessment exam2", 2),
        ("THE-101 CCC Assessment Exam 3", None),
        ("Reading Quiz for Monday", None),
        (None, None),
    ])
    def test_exam_number(self, title, expected):
        """Exam 1 and 2 are recognised from their titles; other quizzes aren't."""
        assert exam_number(title) == expected

    @pytest.mark.parametrize("text,expected", [
        ("BP-THE-101", "101"), ("BP-THE-110-GA", "110"), ("THE-110-OL Fall26 BluePrint", "110"),
        ("CCC-110-OG THE-110 CCC Assessment Blueprint", "110"), ("BP-THE-1010", None), ("BP-PHL-101", None),
    ])
    def test_course_number(self, text, expected):
        """A blueprint's course comes from its code or name."""
        assert course_number(text) == expected

    @pytest.mark.parametrize("code,expected", [
        ("THE-101-B", "101"), ("THE-115-OL-A", "115"), ("THE-101-GK", "101"),
        ("SND-THE-101-OL", None), ("THE-201-A", None), (None, None),
    ])
    def test_section_number(self, code, expected):
        """Only THE-101/110/115 sections count; sandboxes (SND-) don't."""
        assert section_number(code) == expected

    def test_format_local_uses_eastern_time(self):
        """03:59:59Z on Sep 13 is 11:59 PM on Saturday Sep 12 Eastern time."""
        assert format_local("2026-09-13T03:59:59Z") == "Sat Sep 12, 2026 11:59 PM"
        assert format_local(None) == ""
        assert format_local("not a date") == ""

    def test_exam_dates_ignore_seconds(self):
        """11:59:00 PM and 11:59:59 PM are the same due time to staff."""
        a = {"unlock_at": None, "due_at": "2026-09-13T03:59:00Z", "lock_at": None}
        b = {"unlock_at": None, "due_at": "2026-09-13T03:59:59+00:00", "lock_at": None}
        assert exam_dates(a) == exam_dates(b)

    def test_describe_dates(self):
        """Dates read as a span, with the due date only when it differs from the end."""
        exam = group_exams([quiz(1)])[1][0]
        assert describe_dates(exam) == "Sep 6 12:00 AM – Sep 12 11:59 PM"
        exam["lock_at"] = "2026-09-20T03:59:59Z"
        assert describe_dates(exam) == "Sep 6 12:00 AM – Sep 19 11:59 PM (due Sep 12 11:59 PM)"
        assert describe_dates({}) == "no start – no end"

    @pytest.mark.parametrize("text,campus", [
        ("BP-THE-101-GA", "gaming"), ("THE-115-GA-1", "gaming"), ("THE-110-GA", "gaming"),
        ("THE-101-G", "main"), ("BP-THE-101", "main"), ("THE-110-OL Fall26 BluePrint", "main"),
        ("Foundations Gaming Blueprint BP-THE-101-GA", "gaming"),
    ])
    def test_campus_of(self, text, campus):
        """Gaming, Austria courses end in -GA; section letter -G is not Gaming."""
        assert campus_of(text) == campus

    @pytest.mark.parametrize("code,gk", [
        ("THE-101-GK", True), ("THE-101-GK-CC", True), ("THE-115-GK", True),
        ("THE-101-G", False), ("THE-101-GA", False), (None, False),
    ])
    def test_is_gk(self, code, gk):
        """GK dual-enrollment sections are recognised so they can be skipped."""
        assert is_gk(code) is gk

    def test_expected_exam_is_eastern_midnight_to_1159pm(self):
        """Open at 12:00 AM, due and until at 11:59 PM, Eastern time, across DST."""
        assert expected_exam("2026-09-06", "2026-09-12") == {
            "unlock_at": "2026-09-06T04:00:00Z",
            "due_at": "2026-09-13T03:59:00Z", "lock_at": "2026-09-13T03:59:00Z",
        }
        winter = expected_exam("2027-01-24", "2027-01-30")
        assert winter["unlock_at"] == "2027-01-24T05:00:00Z"
        assert winter["lock_at"] == "2027-01-31T04:59:00Z"

    def test_expected_dates_by_campus(self):
        """The form's eight dates become expected exams by campus and number."""
        assert set(EXPECTED) == {"main", "gaming"}
        assert EXPECTED["gaming"][2]["lock_at"] == "2026-11-19T04:59:00Z"
        assert EXPECTED["main"][2]["lock_at"] == "2026-11-15T04:59:00Z"

    def test_group_exams_keeps_only_exams(self):
        """Other quizzes are dropped and copies of one exam are kept together."""
        exams = group_exams([quiz(1), quiz(1, qid=5, child=False), {"title": "Reading Quiz"}, quiz(2)])
        assert len(exams[1]) == 2 and len(exams[2]) == 1
        assert exams[1][1]["from_blueprint"] is False


class TestBlueprintIssues:
    def check(self, quizzes, *, unsynced=0, other=0):
        """Issues for a blueprint holding `quizzes` (dates aside)."""
        return blueprint_issues(group_exams(quizzes),
                                unsynced_changes=unsynced, other_term_associations=other)

    def test_healthy_blueprint_has_no_issues(self):
        """Both exams, published, locked, dated in the term, synced, no old associations."""
        assert self.check(both_exams(child=False)) == []

    def test_missing_and_duplicate_exams(self):
        """A missing exam and a doubled one are both reported."""
        issues = self.check([quiz(1), quiz(1, qid=9)])
        assert "Exam 1 appears 2 times" in issues
        assert "Exam 2 not found" in issues

    def test_unpublished_and_unlocked(self):
        """Scribe step 8: the exam must be locked again after editing."""
        issues = self.check([quiz(1, published=False, locked=False), quiz(2, **EXAM2)])
        assert "Exam 1 is unpublished" in issues
        assert "Exam 1 is unlocked: lock it again in the blueprint" in issues

    def test_sync_and_associations(self):
        """Unsynced changes and other terms' associations each get one issue."""
        issues = self.check(both_exams(), unsynced=1, other=6)
        assert "1 unsynced change: sync the blueprint" in issues
        assert "6 associated courses from other terms: remove the old associations" in issues


def bp_row(code, *, due2="2026-11-15T04:59:59Z", in_term=1, time_limit=25, campus="main"):
    """A blueprint review row with just what add_date_issues and add_peer_issues read."""
    exams = group_exams([quiz(1, time_limit=time_limit), quiz(2, **{**EXAM2, "due": due2, "lock": due2})])
    return {"course_code": code, "campus": campus, "sections_this_term": in_term, "issues": [],
            "error": None, "exam1": exams[1][0], "exam2": exams[2][0]}


class TestDateIssues:
    def test_matching_blueprints_have_no_issue(self):
        """11:59:59 PM in Canvas matches the expected 11:59 PM; each campus has its own dates."""
        rows = [bp_row("BP-THE-101"), bp_row("BP-THE-101-GA", campus="gaming", due2="2026-11-19T04:59:59Z")]
        add_date_issues(rows, EXPECTED)
        assert rows[0]["issues"] == [] and rows[1]["issues"] == []

    def test_wrong_dates_are_flagged_against_the_campus(self):
        """Fall 2026: BP-THE-115-GA kept the main-campus Exam 2 close (Nov 14) instead of Nov 18."""
        rows = [bp_row("BP-THE-115-GA", campus="gaming")]
        add_date_issues(rows, EXPECTED)
        assert rows[0]["issues"] == [
            "Exam 2 dates are Nov 8 12:00 AM – Nov 14 11:59 PM; expected Nov 8 12:00 AM – "
            "Nov 18 11:59 PM: unlock it, change the dates and lock it again"
        ]

    def test_wrong_time_and_missing_dates(self):
        """A close at 11:00 PM, or no dates at all, are wrong too."""
        rows = [bp_row("A", due2="2026-11-15T04:00:00Z")]
        rows[0]["exam1"].update(unlock_at=None, due_at=None, lock_at=None)
        add_date_issues(rows, EXPECTED)
        assert rows[0]["issues"][0].startswith("Exam 1 dates are no start – no end; expected Sep 6")
        assert "Nov 14 11:00 PM" in rows[0]["issues"][1]

    def test_unused_blueprints_are_skipped_while_others_are_used(self):
        """Last spring's blueprint isn't held to this term's dates."""
        rows = [bp_row("A"), bp_row("OLD", due2="2026-04-19T03:59:59Z", in_term=0)]
        add_date_issues(rows, EXPECTED)
        assert rows[1]["issues"] == []

    def test_all_blueprints_checked_before_any_association(self):
        """A term reviewed before its sections are associated checks every blueprint."""
        rows = [bp_row("A", in_term=0), bp_row("B", in_term=0, due2="2026-11-19T04:59:59Z")]
        add_date_issues(rows, EXPECTED)
        assert rows[0]["issues"] == [] and rows[1]["issues"]

    def test_missing_exam_and_failed_rows_are_skipped(self):
        """A blueprint without the exam, or one that couldn't be read, gets no date issue."""
        rows = [bp_row("A"), {**bp_row("B"), "exam2": None}, {**bp_row("C", due2=None), "error": "403"}]
        add_date_issues(rows, EXPECTED)
        assert all(r["issues"] == [] for r in rows)


class TestPeerIssues:
    def test_odd_settings_are_flagged(self):
        """A different time limit stands out."""
        rows = [bp_row("A"), bp_row("B"), bp_row("C", time_limit=30)]
        add_peer_issues(rows)
        assert rows[0]["issues"] == []
        assert rows[2]["issues"] == [
            "Exam 1 time limit/attempts differ from most blueprints "
            "(this: 30 min, 1 attempt(s); most: 25 min, 1 attempt(s))"
        ]

    def test_dates_are_not_compared(self):
        """Dates are checked against the form, not against each other."""
        rows = [bp_row("A"), bp_row("B"), bp_row("GA", due2="2026-11-19T04:59:59Z")]
        add_peer_issues(rows)
        assert all(r["issues"] == [] for r in rows)

    def test_no_clear_majority_or_too_few(self):
        """Two blueprints, or a tie, decide nothing."""
        two = [bp_row("A"), bp_row("B", time_limit=30)]
        add_peer_issues(two)
        assert all(r["issues"] == [] for r in two)
        tie = [bp_row("A"), bp_row("B"), bp_row("C", time_limit=30), bp_row("D", time_limit=30)]
        add_peer_issues(tie)
        assert all(r["issues"] == [] for r in tie)


BLUEPRINT = {"course_id": 1, "course_code": "BP-THE-101", "name": "Foundations", "course_number": "101",
             "campus": "main",
             "exam1": group_exams([quiz(1)])[1][0], "exam2": group_exams([quiz(2, **EXAM2)])[2][0]}
GOOD_MODULES = [{"name": "Week 1", "position": 1, "items_count": 3},
                {"name": "Week 2", "position": 2, "items_count": 3},
                {"name": "Catechism Assessment", "position": 3, "items_count": 3},
                {"name": "Week 3", "position": 4, "items_count": 3}]
GOOD_PAGES = [{"title": "Catechism Assessment Information"}]
GOOD_GROUPS = [{"name": "CCC Assessments", "assignments": [{"id": 1}]},
               {"name": "Reading Quizzes", "assignments": [{"id": 2}]}]


def check_section(**overrides):
    """Issues and facts for a section that is fine unless overridden."""
    kwargs = dict(number="101", campus="main", expected=EXPECTED["main"], blueprint=BLUEPRINT,
                  quizzes=both_exams(),
                  modules=GOOD_MODULES, pages=GOOD_PAGES, groups=GOOD_GROUPS)
    kwargs.update(overrides)
    return section_issues(**kwargs)


class TestSectionIssues:
    def test_clean_section(self):
        """Everything in place: no issues, and the module follows Week 2."""
        issues, facts = check_section()
        assert issues == []
        assert facts["module_after"] == "Week 2"
        assert facts["exam1"]["quiz_id"] == 101

    def test_unassociated_section_without_content_gets_one_issue(self):
        """GK sections: one issue, not one per missing piece."""
        issues, facts = check_section(blueprint=None, quizzes=[], modules=[], pages=[], groups=[])
        assert issues == ["Not associated with a Catechism Assessment blueprint (no Catechism content)"]
        assert facts == {"module_after": "", "exam1": None, "exam2": None}

    def test_unassociated_section_with_content(self):
        """A section with the exams but no blueprint is still checked in full."""
        issues, _ = check_section(blueprint=None)
        assert issues == ["Not associated with a Catechism Assessment blueprint"]

    def test_wrong_blueprint(self):
        """A THE-115 section on the THE-101 blueprint."""
        issues, _ = check_section(number="115")
        assert issues == ["Associated with BP-THE-101, a THE-101 blueprint"]

    def test_duplicate_exam_without_lock(self):
        """Scribe step 33: delete the copy without the lock icon."""
        issues, facts = check_section(quizzes=[quiz(1, child=False, qid=7), quiz(1), quiz(2, **EXAM2)])
        assert issues == ["Exam 1 appears 2 times (1 without the blueprint lock: delete it)"]
        assert facts["exam1"]["quiz_id"] == 101  # the blueprint's copy is the one reported

    def test_exam_not_from_blueprint_and_missing(self):
        """An only copy with no lock, and a missing exam."""
        issues, _ = check_section(quizzes=[quiz(1, child=False)])
        assert "Exam 1 did not come from the blueprint (no lock icon)" in issues
        assert "Exam 2 is missing" in issues

    def test_unpublished_and_out_of_sync(self):
        """The blueprint has the right dates but the section's copy doesn't: sync."""
        issues, _ = check_section(quizzes=[quiz(1, published=False),
                                           quiz(2, **{**EXAM2, "due": "2026-11-19T04:59:59Z",
                                                      "lock": "2026-11-19T04:59:59Z"})])
        assert "Exam 1 is unpublished" in issues
        assert ("Exam 2 dates are Nov 8 12:00 AM – Nov 18 11:59 PM; expected Nov 8 12:00 AM – "
                "Nov 14 11:59 PM: sync the blueprint") in issues

    def test_wrong_dates_from_a_wrong_blueprint(self):
        """Both blueprint and section are wrong: fix the blueprint first."""
        wrong = dict(due="2026-11-19T04:59:59Z", lock="2026-11-19T04:59:59Z")
        blueprint = {**BLUEPRINT, "exam2": group_exams([quiz(2, **{**EXAM2, **wrong})])[2][0]}
        issues, _ = check_section(blueprint=blueprint, quizzes=[quiz(1), quiz(2, **{**EXAM2, **wrong})])
        assert issues[0].endswith(": fix the blueprint, then sync")

    def test_wrong_dates_on_a_copy_without_the_lock(self):
        """A copy not from the blueprint is changed in the section itself."""
        issues, _ = check_section(quizzes=[quiz(1, child=False, unlock="2026-09-07T04:00:00Z"),
                                           quiz(2, **EXAM2)])
        assert issues[-1].endswith(": change them in the section")

    def test_gaming_section_uses_gaming_dates(self):
        """A Gaming section closing Exam 2 on Nov 18 is right; on Nov 14 it is not."""
        gaming_bp = {**BLUEPRINT, "course_code": "BP-THE-101-GA", "campus": "gaming"}
        late = dict(due="2026-11-19T04:59:59Z", lock="2026-11-19T04:59:59Z")
        issues, _ = check_section(campus="gaming", expected=EXPECTED["gaming"], blueprint=gaming_bp,
                                  quizzes=[quiz(1), quiz(2, **{**EXAM2, **late})])
        assert issues == []
        issues, _ = check_section(campus="gaming", expected=EXPECTED["gaming"], blueprint=gaming_bp)
        assert len(issues) == 1 and "expected Nov 8 12:00 AM – Nov 18 11:59 PM" in issues[0]

    def test_campus_mismatch(self):
        """A Gaming section on a main-campus blueprint."""
        issues, _ = check_section(campus="gaming", expected=EXPECTED["main"])
        assert issues == ["A Gaming, Austria section associated with BP-THE-101, "
                          "a Main campus & online blueprint"]

    def test_module_missing_empty_and_misplaced(self):
        """Scribe steps 23-27 and 43-44."""
        issues, _ = check_section(modules=[{"name": "Week 1", "position": 1},
                                           {"name": "Catechism Assessment", "position": 2, "items_count": 0}])
        assert "1 empty 'Catechism Assessment' module: delete" in issues
        assert "The 'Catechism Assessment' module is empty" in issues

        issues, facts = check_section(modules=[{"name": "Week 1", "position": 1, "items_count": 1},
                                               {"name": "Week 15", "position": 2, "items_count": 1},
                                               {"name": "Catechism Assessment", "position": 3, "items_count": 3}])
        assert facts["module_after"] == "Week 15"
        assert any("is not among the weeks (it follows Week 15)" in i for i in issues)

        issues, _ = check_section(modules=[{"name": "Week 1", "position": 1}])
        assert "No 'Catechism Assessment' module" in issues

    def test_module_without_weeks_is_not_judged(self):
        """Courses organised without weeks can't be checked for placement."""
        issues, facts = check_section(modules=[{"name": "Catechism Assessment", "position": 1, "items_count": 3},
                                               {"name": "Course Content", "position": 2, "items_count": 9}])
        assert issues == [] and facts["module_after"] == "(first module)"

    def test_two_filled_modules(self):
        """Two Catechism modules with content is a duplicate too."""
        mod = {"name": "Catechism Assessment", "items_count": 3}
        issues, _ = check_section(modules=[{**mod, "position": 1}, {**mod, "position": 2}])
        assert "2 'Catechism Assessment' modules have content" in issues

    def test_info_pages(self):
        """Scribe step 29: keep one information page."""
        issues, _ = check_section(pages=GOOD_PAGES * 3 + [{"title": "Other page"}])
        assert issues == ["3 'Catechism Assessment Information' pages: keep one, delete 2"]
        issues, _ = check_section(pages=[])
        assert issues == ["No 'Catechism Assessment Information' page"]

    def test_empty_groups(self):
        """Scribe steps 38-41: empty Assignments and CCC Assessments groups."""
        groups = GOOD_GROUPS + [{"name": "Assignments", "assignments": []},
                                {"name": "CCC Assessments", "assignments": []},
                                {"name": "ccc assessments", "assignments": None}]
        issues, _ = check_section(groups=groups)
        assert issues == ["1 empty 'Assignments' assignment group: delete",
                          "2 empty 'CCC Assessments' assignment groups: delete"]

    def test_only_group_is_never_flagged(self):
        """Canvas keeps at least one group, so a lone empty one is fine."""
        issues, _ = check_section(groups=[{"name": "Assignments", "assignments": []}])
        assert issues == []
