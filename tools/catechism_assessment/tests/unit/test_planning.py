"""Tests for the update's rules: which blueprint, what changes, what to clean up."""

from __future__ import annotations

from tools.catechism_assessment.checks import (
    blueprint_module_issue,
    expected_exam,
    placement_move,
    section_issues,
    week_two,
)
from tools.catechism_assessment.planning import (
    blueprint_changes,
    blueprint_options,
    blueprint_season,
    choose_blueprint,
    is_online,
    section_cleanup,
    section_module_move,
    term_season,
)


def bp(course_id, code, number, campus="main", name=""):
    """A review blueprint row."""
    return {"course_id": course_id, "course_code": code, "name": name or code,
            "course_number": number, "campus": campus, "error": None}


BLUEPRINTS = [
    bp(1, "BP-THE-101", "101"),
    bp(2, "BP-THE-101-GA", "101", "gaming"),
    bp(3, "BP-THE-110-OG", "110"),
    bp(4, "BP-THE-110-GA", "110", "gaming"),
    bp(5, "THE-110-OL Fall BluePrint", "110"),
    bp(6, "THE-110-OL Spring BluePrint", "110"),
    bp(7, "THE-110-OL Fall26 BluePrint", "110"),
    bp(8, "BP-THE-115", "115"),
]


def section(code, number, campus="main", current=None):
    """A review section row."""
    return {"course_id": 100, "course_code": code, "course_number": number,
            "campus": campus, "blueprint_id": current}


def mod(mid, name, position, items_count=1, items=None):
    """A module payload."""
    m = {"id": mid, "name": name, "position": position, "items_count": items_count}
    if items is not None:
        m["items"] = items
    return m


class TestSmallReaders:
    def test_seasons(self):
        assert term_season("2026-2027 - Fall") == "fall"
        assert term_season("2026-2027 - Spring") == "spring"
        assert term_season("2026-2027 - Summer") == "summer"
        assert term_season("Default Term") is None

    def test_blueprint_season_needs_the_plain_name(self):
        """ "Fall26 BluePrint" is not the normal Fall blueprint."""
        assert blueprint_season("THE-110-OL Fall BluePrint") == "fall"
        assert blueprint_season("THE-110-OL Spring Blueprint") == "spring"
        assert blueprint_season("THE-110-OL Fall26 BluePrint") is None
        assert blueprint_season("BP-THE-110-OG") is None

    def test_online(self):
        assert is_online("THE-110-OL-A") and is_online("THE-110-OL Fall BluePrint")
        assert not is_online("THE-110-OLD") and not is_online("BP-THE-110-OG")


class TestChooseBlueprint:
    def test_on_ground_and_gaming(self):
        assert choose_blueprint(section("THE-110-A", "110"), BLUEPRINTS, "fall") == (3, "")
        assert choose_blueprint(section("THE-110-GA-1", "110", "gaming"), BLUEPRINTS, "fall") == (4, "")
        assert choose_blueprint(section("THE-101-B", "101"), BLUEPRINTS, "spring") == (1, "")

    def test_101_and_115_online_share_the_on_ground_blueprint(self):
        assert choose_blueprint(section("THE-115-OL-A", "115"), BLUEPRINTS, "fall") == (8, "")
        assert choose_blueprint(section("THE-101-OL-J", "101"), BLUEPRINTS, "fall") == (1, "")

    def test_110_online_follows_the_term(self):
        assert choose_blueprint(section("THE-110-OL-A", "110"), BLUEPRINTS, "fall") == (5, "")
        assert choose_blueprint(section("THE-110-OL-A", "110"), BLUEPRINTS, "spring") == (6, "")

    def test_110_online_in_summer_needs_a_choice(self):
        choice, note = choose_blueprint(section("THE-110-OL-A", "110"), BLUEPRINTS, "summer")
        assert choice is None and "pick the online blueprint" in note

    def test_already_on_another_online_blueprint_stays(self):
        """Moving to another full-course blueprint would copy its whole course in."""
        choice, note = choose_blueprint(section("THE-110-OL-A", "110", current=7), BLUEPRINTS, "fall")
        assert choice == 7
        assert "THE-110-OL Fall BluePrint would copy its whole course" in note

    def test_on_ground_section_on_an_online_blueprint_moves(self):
        assert choose_blueprint(section("THE-110-B", "110", current=5), BLUEPRINTS, "fall") == (3, "")

    def test_no_match(self):
        choice, note = choose_blueprint(section("THE-115-GA-1", "115", "gaming"), BLUEPRINTS, "fall")
        assert choice is None and "No matching blueprint" in note

    def test_two_matches_keep_the_current_or_ask(self):
        two = BLUEPRINTS + [bp(9, "BP-THE-115-NEW", "115")]
        assert choose_blueprint(section("THE-115-A", "115", current=9), two, "fall") == (9, "")
        choice, note = choose_blueprint(section("THE-115-A", "115"), two, "fall")
        assert choice is None and "More than one" in note

    def test_failed_blueprints_are_never_chosen(self):
        broken = [{**b, "error": "403"} if b["course_id"] == 3 else b for b in BLUEPRINTS]
        assert choose_blueprint(section("THE-110-A", "110"), broken, "fall")[0] is None

    def test_options_are_the_course_numbers_blueprints(self):
        options = blueprint_options(section("THE-110-A", "110"), BLUEPRINTS)
        assert [o["course_id"] for o in options] == [3, 4, 5, 6, 7]
        assert options[1] == {"course_id": 4, "label": "BP-THE-110-GA", "campus": "gaming"}


class TestPlacement:
    def test_week_two_names(self):
        mods = [mod(1, "Week 1", 1), mod(2, "Week 20", 2), mod(3, "Module 2: Reason", 3)]
        assert week_two(mods)["id"] == 3
        assert week_two([mod(1, "Week 2 - Jesus", 1)])["id"] == 1
        assert week_two([mod(1, "Tue 9/1", 1)]) is None

    def test_move_counts_rank_without_the_module(self):
        """Positions can have gaps; the move is by rank among the other modules."""
        mods = [mod(1, "Catechism Assessment", 3), mod(2, "Week 1", 6), mod(3, "Week 2", 9),
                mod(4, "Week 3", 12)]
        assert placement_move(mods, mods[0]) == 3
        mods = [mod(2, "Week 1", 1), mod(3, "Week 2", 2), mod(4, "Week 3", 4), mod(1, "Catechism Assessment", 7)]
        assert placement_move(mods, mods[3]) == 3

    def test_in_place_or_no_week_two(self):
        mods = [mod(2, "Week 1", 1), mod(3, "Week 2", 2), mod(1, "Catechism Assessment", 4)]
        assert placement_move(mods, mods[2]) is None
        mods = [mod(1, "Catechism Assessment", 1), mod(2, "Tue 9/1", 2)]
        assert placement_move(mods, mods[0]) is None

    def test_section_issue_requires_right_after_week_two(self):
        mods = [mod(2, "Week 1", 1), mod(3, "Week 2", 2), mod(4, "Week 3", 3),
                mod(1, "Catechism Assessment", 4)]
        issues, facts = section_issues(number="101", blueprint=None, quizzes=[], modules=mods,
                                       pages=[{"title": "Catechism Assessment Information"}], groups=[])
        assert facts["module_after"] == "Week 3"
        assert any(i.startswith("The 'Catechism Assessment' module follows Week 3, not Week 2")
                   for i in issues)

    def test_blueprint_module_issue(self):
        assert blueprint_module_issue([mod(1, "Catechism Assessment", 1)]) is None
        mods = [mod(2, "Week 1", 1), mod(1, "Catechism Assessment", 2), mod(3, "Week 2", 3)]
        assert "follows Week 1, not Week 2" in blueprint_module_issue(mods)


class TestBlueprintChanges:
    EXPECTED = {1: expected_exam("2026-09-06", "2026-09-12"), 2: expected_exam("2026-11-08", "2026-11-14")}

    def row(self, **exam2):
        """A blueprint row whose Exam 1 is right and Exam 2 has ``exam2`` overrides."""
        exam1 = {"quiz_id": 11, "locked": True, **self.EXPECTED[1]}
        return {"exam1": exam1, "exam2": {"quiz_id": 12, "locked": True, **self.EXPECTED[2], **exam2}}

    def test_nothing_to_do(self):
        changes = blueprint_changes(self.row(), expected=self.EXPECTED, modules=[], associated=[],
                                    term_name="2026-2027 - Fall")
        assert changes == {"exams": [], "module_move": None, "remove_other_terms": [], "notes": []}

    def test_dates_lock_and_old_terms(self):
        changes = blueprint_changes(
            self.row(lock_at="2026-11-16T04:59:00Z", locked=False), expected=self.EXPECTED,
            modules=[mod(2, "Week 1", 1), mod(3, "Week 2: Theology", 2), mod(4, "Week 3", 3),
                     mod(1, "Catechism Assessment", 4)],
            associated=[{"id": 20, "course_code": "THE-110-OL-A", "term_name": "2026-2027 - Fall"},
                        {"id": 99, "course_code": "THE-110-OL-A", "term_name": "2025-2026 - Fall"}],
            term_name="2026-2027 - Fall",
        )
        [exam] = changes["exams"]
        assert exam["exam"] == 2 and exam["quiz_id"] == 12 and exam["set_dates"] and exam["lock"]
        assert exam["dates"] == self.EXPECTED[2]
        assert exam["to"] == "Nov 8 12:00 AM – Nov 14 11:59 PM"
        assert changes["module_move"] == {"module_id": 1, "position": 3, "after": "Week 2: Theology"}
        assert changes["remove_other_terms"] == [
            {"course_id": 99, "course_code": "THE-110-OL-A", "term_name": "2025-2026 - Fall"}]

    def test_missing_exam_is_a_note(self):
        row = self.row()
        row["exam1"] = None
        changes = blueprint_changes(row, expected=self.EXPECTED, modules=[], associated=[], term_name="")
        assert changes["notes"] == ["Exam 1 not found: its dates can't be set"]


def quiz(qid, n, child, assignment_id=None):
    """A section quiz payload."""
    return {"id": qid, "title": f"THE-101 CCC Assessment Exam {n}",
            "is_master_course_child_content": child, "assignment_id": assignment_id}


class TestSectionCleanup:
    def test_deletes_only_what_the_blueprint_copy_replaces(self):
        quizzes = [quiz(1, 1, True, 501), quiz(2, 1, False, 502), quiz(3, 2, True, 503)]
        pages = [
            {"title": "Catechism Assessment Information", "url": "cai", "is_master_course_child_content": None},
            {"title": "Catechism Assessment Information", "url": "cai-3", "is_master_course_child_content": True},
            {"title": "Catechism Assessment Information", "url": "cai-2", "front_page": True},
        ]
        groups = [
            {"id": 71, "name": "CCC Assessments", "assignments": [{"id": 501}, {"id": 503}]},
            {"id": 72, "name": "Assignments", "assignments": [{"id": 502, "quiz_id": 2}]},
            {"id": 73, "name": "CCC Assessments", "assignments": []},
            {"id": 74, "name": "Papers", "assignments": []},
        ]
        modules = [
            mod(81, "Catechism Assessment", 1, 3, items=[
                {"type": "Page", "page_url": "cai-3"}, {"type": "Quiz", "content_id": 1},
                {"type": "Quiz", "content_id": 3}]),
            mod(82, "Catechism Assessment", 5, 2, items=[
                {"type": "Page", "page_url": "cai"}, {"type": "Quiz", "content_id": 2}]),
        ]
        actions, notes = section_cleanup(quizzes=quizzes, pages=pages, groups=groups, modules=modules)
        assert [(a["action"], a["id"]) for a in actions] == [
            ("delete_quiz", 2), ("delete_page", "cai"), ("delete_group", 72), ("delete_group", 73),
            ("delete_module", 82),
        ]
        assert notes == []

    def test_no_blueprint_copy_means_no_deletes(self):
        quizzes = [quiz(1, 1, False), quiz(2, 1, False), quiz(3, 2, False)]
        pages = [{"title": "Catechism Assessment Information", "url": "a"},
                 {"title": "Catechism Assessment Information", "url": "b"}]
        actions, notes = section_cleanup(quizzes=quizzes, pages=pages, groups=[],
                                         modules=[mod(81, "Catechism Assessment", 1, 3, items=[{}])])
        assert actions == []
        assert "Exam 1 has no copy from the blueprint: check it by hand" in notes
        assert any("none from the blueprint" in n for n in notes)

    def test_last_group_is_kept(self):
        actions, _ = section_cleanup(quizzes=[], pages=[], modules=[],
                                     groups=[{"id": 1, "name": "Assignments", "assignments": []}])
        assert actions == []

    def test_module_move(self):
        mods = [mod(1, "Catechism Assessment", 1, 3), mod(2, "Week 1", 2), mod(3, "Week 2", 3)]
        assert section_module_move(mods) == ({"module_id": 1, "position": 3}, None)
        assert section_module_move([mod(1, "Catechism Assessment", 1), mod(2, "Tue 9/1", 2)]) == (
            None, "No Week 2 module: place the 'Catechism Assessment' module by hand")
        assert section_module_move([mod(2, "Week 2", 1), mod(1, "Catechism Assessment", 2)]) == (None, None)
