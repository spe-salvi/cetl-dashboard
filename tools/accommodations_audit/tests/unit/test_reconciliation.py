"""Unit tests for the gold-standard ↔ Canvas reconciliation engine."""

from __future__ import annotations

from tools.accommodations_audit.gold_standard import ApprovedAccommodation
from tools.accommodations_audit.reconciliation import (
    canvas_course_key_from_sis,
    reconcile,
)
from tools.accommodations_audit.repos.base import AccommodationType


def _approved(
    student_id="111", course_key="PHL-212-OL-C", atype=AccommodationType.EXTRA_TIME,
    request_id="R1", first="Jo", last="Smith",
):
    """An approved report record; defaults to student 111 with 1.5x extra time in PHL-212-OL-C."""
    return ApprovedAccommodation(
        request_id=request_id, student_id=student_id, last_name=last, first_name=first,
        email="jo@x.edu", semester_requested="Fall 26", nonacademic=False,
        course_raw=f"Course ({course_key.replace('-', ' ')})" if course_key else "Course",
        course_key=course_key,
        instructor="I. Structor", campus="OL",
        accommodation_raw="Extended Test Time 1.5x", accommodation_type=atype,
        approved_at=None,
    )


def _row(
    course_id=1, course_name="Ethics", quiz_id=100, quiz_title="Quiz 1",
    user_id=222, item_id=None, sis_course_id="202120-PHL-212-OL-C",
    sis_user_id="111", user_name="Jo Smith",
    accommodation_type="extra_time", has_accommodation=True,
):
    """One serialised audit row; defaults to student 111 with extra time on Quiz 1 in PHL 212."""
    return {
        "course_id": course_id, "course_name": course_name,
        "quiz_id": quiz_id, "quiz_title": quiz_title,
        "user_id": user_id, "item_id": item_id,
        "sis_course_id": sis_course_id, "sis_user_id": sis_user_id,
        "user_name": user_name,
        "accommodation_type": accommodation_type,
        "has_accommodation": has_accommodation,
    }


# ---------------------------------------------------------------------------
# canvas_course_key_from_sis
# ---------------------------------------------------------------------------

class TestCanvasCourseKeyFromSis:
    """canvas_course_key_from_sis: turning a Canvas SIS course ID into the report's course key."""
    def test_strips_leading_term_code(self):
        """The leading all-digit term code is dropped."""
        assert canvas_course_key_from_sis("202120-BUS-601-OL-1A") == "BUS-601-OL-1A"

    def test_no_modality_token(self):
        """An SIS ID without a modality token still converts."""
        assert canvas_course_key_from_sis("202210-THE-110-A") == "THE-110-A"

    def test_no_term_prefix_uses_whole_thing(self):
        """Without a numeric term prefix the whole ID is the key."""
        assert canvas_course_key_from_sis("PHL-212-OL-C") == "PHL-212-OL-C"

    def test_none_returns_none(self):
        """None has no key."""
        assert canvas_course_key_from_sis(None) is None

    def test_empty_returns_none(self):
        """An empty string has no key."""
        assert canvas_course_key_from_sis("") is None

    def test_single_segment_no_term_digit_returns_as_is(self):
        """A single non-numeric segment is returned unchanged."""
        assert canvas_course_key_from_sis("PHL") == "PHL"

    def test_matches_gold_standard_extraction(self):
        """The whole point: both sides must normalize to the same string."""
        from tools.accommodations_audit.gold_standard import extract_course_key
        gold_key = extract_course_key("Foundations of Ethics (PHL 212 OL  C)")
        canvas_key = canvas_course_key_from_sis("202120-PHL-212-OL-C")
        assert gold_key == canvas_key == "PHL-212-OL-C"


# ---------------------------------------------------------------------------
# OK / MISSING — the headline findings
# ---------------------------------------------------------------------------

class TestOkAndMissing:
    """Approved accommodations that Canvas does or doesn't reflect."""
    def test_approved_and_present_is_ok(self):
        """Approved and set in Canvas is 'ok'."""
        gold = [_approved()]
        rows = [_row(has_accommodation=True)]
        result = reconcile(gold, rows)

        assert len(result.findings) == 1
        assert result.findings[0].kind == "ok"
        assert result.summary.ok == 1
        assert result.summary.missing == 0

    def test_approved_and_absent_is_missing(self):
        """Approved but not set in Canvas is 'missing'."""
        gold = [_approved()]
        rows = [_row(has_accommodation=False)]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "missing"
        assert result.summary.missing == 1

    def test_finding_carries_request_id_and_quiz_info(self):
        """A finding names the report request and the quiz it was checked on."""
        gold = [_approved(request_id="R42")]
        rows = [_row(quiz_id=999, quiz_title="Midterm")]
        result = reconcile(gold, rows)

        f = result.findings[0]
        assert f.request_id == "R42"
        assert f.quiz_id == 999
        assert f.quiz_title == "Midterm"

    def test_multiple_quizzes_produce_multiple_findings(self):
        """Same student+course+type, two quizzes — one finding each."""
        gold = [_approved()]
        rows = [
            _row(quiz_id=100, has_accommodation=True),
            _row(quiz_id=101, has_accommodation=False),
        ]
        result = reconcile(gold, rows)

        assert len(result.findings) == 2
        kinds = {f.quiz_id: f.kind for f in result.findings}
        assert kinds == {100: "ok", 101: "missing"}


# ---------------------------------------------------------------------------
# EXTRA — configured in Canvas, no approval found
# ---------------------------------------------------------------------------

class TestExtra:
    """Settings in Canvas that no approval covers."""
    def test_unapproved_configuration_is_extra(self):
        """Extra time set in Canvas with no approval is 'extra'."""
        gold: list[ApprovedAccommodation] = []
        rows = [_row(has_accommodation=True)]
        result = reconcile(gold, rows)

        assert len(result.findings) == 1
        assert result.findings[0].kind == "extra"
        assert result.findings[0].request_id is None
        assert result.summary.extra == 1

    def test_false_has_accommodation_not_reported_as_extra(self):
        """No accommodation configured, no approval — nothing to report."""
        gold: list[ApprovedAccommodation] = []
        rows = [_row(has_accommodation=False)]
        result = reconcile(gold, rows)
        assert result.findings == []

    def test_matched_approval_does_not_also_produce_extra(self):
        """A setting covered by an approval isn't also reported as extra."""
        gold = [_approved()]
        rows = [_row(has_accommodation=True)]
        result = reconcile(gold, rows)

        kinds = [f.kind for f in result.findings]
        assert kinds == ["ok"]  # not ["ok", "extra"]

    def test_extra_uses_row_user_name_not_gold_standard(self):
        """An extra finding takes the student's name from Canvas, since there's no report row."""
        gold: list[ApprovedAccommodation] = []
        rows = [_row(has_accommodation=True, user_name="Row Name")]
        result = reconcile(gold, rows)
        assert result.findings[0].student_name == "Row Name"

    def test_spell_check_never_produces_extra(self):
        """No student attribution for spell_check — extras aren't computable."""
        gold: list[ApprovedAccommodation] = []
        rows = [_row(
            user_id=None, item_id=5, accommodation_type="spell_check",
            has_accommodation=True,
        )]
        result = reconcile(gold, rows)
        assert result.findings == []


# ---------------------------------------------------------------------------
# unmatched_student
# ---------------------------------------------------------------------------

class TestUnmatchedStudent:
    """Approved students who don't appear in the audit at all."""
    def test_student_not_in_any_row_is_unmatched(self):
        """A student ID absent from every audit row is 'unmatched_student'."""
        gold = [_approved(student_id="999")]
        rows = [_row(sis_user_id="111")]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "unmatched_student"
        assert result.summary.unmatched_student == 1

    def test_note_is_present(self):
        """An unmatched-student finding explains itself in its note."""
        gold = [_approved(student_id="999")]
        rows = [_row(sis_user_id="111")]
        result = reconcile(gold, rows)
        assert "SIS ID" in result.findings[0].note


# ---------------------------------------------------------------------------
# course_not_in_scope
# ---------------------------------------------------------------------------

class TestCourseNotInScope:
    """Approvals for a course the audit didn't cover for that student."""
    def test_unparseable_gold_standard_course(self):
        """An approval whose course text couldn't be parsed is 'course_not_in_scope'."""
        gold = [_approved(course_key=None)]
        rows = [_row()]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "course_not_in_scope"
        assert result.summary.course_not_in_scope == 1

    def test_student_matched_but_no_course_with_that_subject_number(self):
        """A known student with no course sharing the subject/number is 'course_not_in_scope'."""
        gold = [_approved(student_id="111", course_key="MTH-101-A")]
        rows = [_row(sis_user_id="111", sis_course_id="202120-PHL-212-OL-C")]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "course_not_in_scope"

    def test_type_not_evaluated_for_matched_course(self):
        """Student+course match, but no rows exist for the requested accommodation type."""
        gold = [_approved(course_key="PHL-212-OL-C", atype=AccommodationType.EXTRA_TIME)]
        rows = [_row(sis_course_id="202120-PHL-212-OL-C", accommodation_type="extra_attempt")]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "course_not_in_scope"
        assert "extra_time" in result.findings[0].note


# ---------------------------------------------------------------------------
# ambiguous_course
# ---------------------------------------------------------------------------

class TestAmbiguousCourse:
    """Approvals that match a course by subject/number but not section."""
    def test_same_subject_number_different_section_is_ambiguous(self):
        """Same subject and number, different section, is 'ambiguous_course' rather than a guess."""
        gold = [_approved(student_id="111", course_key="PHL-212-OL-C")]
        rows = [_row(sis_user_id="111", sis_course_id="202120-PHL-212-OL-D")]  # section D not C
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "ambiguous_course"
        assert result.summary.ambiguous_course == 1
        assert "PHL-212-OL-D" in result.findings[0].note

    def test_different_subject_number_is_not_ambiguous(self):
        """Different course entirely — course_not_in_scope, not ambiguous."""
        gold = [_approved(student_id="111", course_key="PHL-212-OL-C")]
        rows = [_row(sis_user_id="111", sis_course_id="202120-MTH-101-A")]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "course_not_in_scope"


# ---------------------------------------------------------------------------
# spell_check — course/quiz-level, no student attribution
# ---------------------------------------------------------------------------

class TestSpellCheck:
    """Spell check, which Canvas configures per quiz rather than per student."""
    def _spell_row(self, course_id=1, quiz_id=100, quiz_title="Q1",
                    sis_course_id="202120-PHL-212-OL-C", has_accommodation=True):
        """A spell-check audit row for one essay item in a quiz."""
        return _row(
            course_id=course_id, quiz_id=quiz_id, quiz_title=quiz_title,
            user_id=None, item_id=1, sis_course_id=sis_course_id,
            sis_user_id=None, accommodation_type="spell_check",
            has_accommodation=has_accommodation,
        )

    def test_configured_quiz_is_ok(self):
        """A quiz with spell check enabled is 'ok' for an approved student."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK)]
        rows = [self._spell_row(has_accommodation=True)]
        result = reconcile(gold, rows)

        assert result.findings[0].kind == "ok"
        assert result.findings[0].accommodation_type.value == "spell_check"

    def test_unconfigured_quiz_is_missing(self):
        """A quiz without spell check is 'missing'."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK)]
        rows = [self._spell_row(has_accommodation=False)]
        result = reconcile(gold, rows)
        assert result.findings[0].kind == "missing"

    def test_note_explains_the_limitation(self):
        """Spell-check findings note that Canvas can't attribute the setting to one student."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK)]
        rows = [self._spell_row()]
        result = reconcile(gold, rows)
        assert "not attributable to a specific student" in result.findings[0].note

    def test_course_absent_entirely_is_course_not_in_scope(self):
        """No New Quiz items for the course means 'course_not_in_scope', never 'missing'."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK, course_key="MTH-101-A")]
        rows = [self._spell_row(sis_course_id="202120-PHL-212-OL-C")]
        result = reconcile(gold, rows)
        assert result.findings[0].kind == "course_not_in_scope"

    def test_any_item_true_makes_quiz_ok(self):
        """One item has spell check, another doesn't — quiz counts as configured."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK)]
        row_a = self._spell_row(quiz_id=100, has_accommodation=False)
        row_b = self._spell_row(quiz_id=100, has_accommodation=True)
        row_b["item_id"] = 2
        rows = [row_a, row_b]
        result = reconcile(gold, rows)

        assert len(result.findings) == 1  # aggregated to one finding for quiz 100
        assert result.findings[0].kind == "ok"

    def test_multiple_quizzes_in_course_each_get_a_finding(self):
        """Each quiz in the course gets its own spell-check finding."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK)]
        rows = [
            self._spell_row(quiz_id=100, has_accommodation=True),
            self._spell_row(quiz_id=101, has_accommodation=False),
        ]
        result = reconcile(gold, rows)

        kinds = {f.quiz_id: f.kind for f in result.findings}
        assert kinds == {100: "ok", 101: "missing"}

    def test_unparseable_course_is_course_not_in_scope(self):
        """A spell-check approval with an unparseable course is 'course_not_in_scope'."""
        gold = [_approved(atype=AccommodationType.SPELL_CHECK, course_key=None)]
        rows = [self._spell_row()]
        result = reconcile(gold, rows)
        assert result.findings[0].kind == "course_not_in_scope"


# ---------------------------------------------------------------------------
# Summary integrity
# ---------------------------------------------------------------------------

class TestSummary:
    """The counts returned alongside the findings."""
    def test_summary_counts_match_finding_kinds(self):
        """Each summary counter equals the number of findings of that kind."""
        gold = [
            _approved(request_id="R1", student_id="111", course_key="PHL-212-OL-C"),
            _approved(request_id="R2", student_id="999", course_key="PHL-212-OL-C"),  # unmatched
        ]
        rows = [
            _row(sis_user_id="111", sis_course_id="202120-PHL-212-OL-C", has_accommodation=True),
            _row(sis_user_id="222", sis_course_id="202120-PHL-212-OL-C",
                 accommodation_type="extra_time", has_accommodation=True, user_id=333),
        ]
        result = reconcile(gold, rows)

        from collections import Counter
        actual = Counter(f.kind for f in result.findings)
        assert actual["ok"] == result.summary.ok
        assert actual["unmatched_student"] == result.summary.unmatched_student
        assert actual["extra"] == result.summary.extra

    def test_approved_canvas_relevant_counts_input_length(self):
        """approved_canvas_relevant is the number of report records passed in."""
        gold = [_approved(request_id="R1"), _approved(request_id="R2", student_id="222")]
        result = reconcile(gold, [])
        assert result.summary.approved_canvas_relevant == 2

    def test_empty_inputs_produce_empty_result(self):
        """No records and no rows give no findings and zero counts."""
        result = reconcile([], [])
        assert result.findings == []
        assert result.summary.approved_canvas_relevant == 0


# ---------------------------------------------------------------------------
# split_test
# ---------------------------------------------------------------------------

def _catalog_quiz(title, *, quiz_id=500, student_only=(), sis_course_id="202120-PHL-212-OL-C"):
    """One quiz in the course quiz list that split-test matching reads."""
    return {"course_id": 1, "sis_course_id": sis_course_id, "course_name": "Ethics",
            "quiz_id": quiz_id, "engine": "classic", "title": title,
            "student_only_sis_ids": list(student_only)}


def _split(**kw):
    """A split-test approval for Jo Smith (111) in PHL-212-OL-C."""
    return _approved(atype=AccommodationType.SPLIT_TEST, **kw)


class TestSplitTest:
    """Split-test approvals are checked against the course quiz list, not per-quiz settings."""

    def test_both_parts_found_are_ok(self):
        """Each correctly named part is its own ok finding, with the quiz it found."""
        catalog = [_catalog_quiz("Midterm - Jo Smith Part 1", quiz_id=501),
                   _catalog_quiz("Midterm - Jo Smith Part 2", quiz_id=502),
                   _catalog_quiz("Midterm", quiz_id=503)]
        result = reconcile([_split()], [], catalog)
        assert [(f.kind, f.quiz_id) for f in result.findings] == [("ok", 501), ("ok", 502)]
        assert result.summary.ok == 2
        assert result.findings[0].course_name == "Ethics"

    def test_exception_is_a_possible_match(self):
        """A copy that breaks the naming convention is reported for review, not as ok or missing."""
        catalog = [_catalog_quiz("Midterm - accommodation", student_only=["111"])]
        result = reconcile([_split()], [], catalog)
        [f] = result.findings
        assert f.kind == "possible_match"
        assert result.summary.possible_match == 1

    def test_possible_matches_are_hidden_once_a_clear_match_exists(self):
        """When the convention is followed, look-alikes don't add review noise."""
        catalog = [_catalog_quiz("Midterm - Jo Smith Part 1", quiz_id=501),
                   _catalog_quiz("Midterm - Jo Smith", quiz_id=502)]
        result = reconcile([_split()], [], catalog)
        assert [f.kind for f in result.findings] == ["ok"]

    def test_nothing_found_is_missing(self):
        """A course with quizzes but no copy for the student → missing."""
        result = reconcile([_split()], [], [_catalog_quiz("Midterm")])
        [f] = result.findings
        assert f.kind == "missing"
        assert "1 graded quiz" in f.note

    def test_other_courses_quizzes_dont_count(self):
        """A correctly named copy in a different course is not this course's split test."""
        catalog = [_catalog_quiz("Midterm", sis_course_id="202120-PHL-212-OL-C"),
                   _catalog_quiz("Midterm - Jo Smith Part 1", sis_course_id="202120-BIO-101-A")]
        assert reconcile([_split()], [], catalog).findings[0].kind == "missing"

    def test_course_not_audited_is_not_in_scope(self):
        """No quizzes read for the course → not checked, never 'missing'."""
        result = reconcile([_split()], [], [_catalog_quiz("Midterm", sis_course_id="202120-BIO-101-A")])
        assert result.findings[0].kind == "course_not_in_scope"

    def test_no_catalog_is_not_in_scope(self):
        """Without a quiz list (split test not selected) split tests aren't checked."""
        assert reconcile([_split()], []).findings[0].kind == "course_not_in_scope"

    def test_unparseable_course_is_not_in_scope(self):
        """A report row whose course didn't parse can't be checked."""
        result = reconcile([_split(course_key=None)], [], [_catalog_quiz("Midterm")])
        assert result.findings[0].kind == "course_not_in_scope"

    def test_split_test_never_produces_extra_findings(self):
        """Split-test copies without an approval aren't flagged; only extra time has 'extra'."""
        catalog = [_catalog_quiz("Midterm - Ann Lee Part 1")]
        result = reconcile([], [], catalog)
        assert result.findings == []
