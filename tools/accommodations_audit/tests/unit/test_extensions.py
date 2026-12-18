"""Unit tests for the extensions report: parsing quiz assignments/overrides and building extension rows."""

from __future__ import annotations

import pytest

from tools.accommodations_audit.extensions import (
    compare_to_everyone, extension_rows, needs_sections, usual_dates,
)
from tools.accommodations_audit.models.canvas import (
    Course, QuizAssignment, SectionOverride, StudentOverride,
)
from tools.accommodations_audit.repos.base import AccommodationType

COURSE = Course(course_id=10, name="Ethics", course_code="PHL 212",
                sis_course_id="202610-PHL-212-OL-C", enrollment_term_id=5)


# ---------------------------------------------------------------------------
# QuizAssignment.from_api
# ---------------------------------------------------------------------------

class TestQuizAssignmentParsing:
    """Reading GET /courses/:id/assignments?include[]=overrides payloads."""

    def test_classic_quiz_uses_the_quiz_id(self):
        """A classic quiz's ID is its quiz_id, not the assignment ID."""
        qa = QuizAssignment.from_api(10, {"id": 500, "quiz_id": 77, "is_quiz_assignment": True,
                                         "name": "Midterm", "due_at": "2026-03-01T04:59:00Z"})
        assert (qa.engine, qa.quiz_id, qa.assignment_id, qa.title) == ("classic", 77, 500, "Midterm")
        assert qa.due_at == "2026-03-01T04:59:00Z"

    def test_new_quiz_uses_the_assignment_id(self):
        """A New Quiz is an LTI assignment whose quiz ID is the assignment ID."""
        qa = QuizAssignment.from_api(10, {"id": 600, "is_quiz_lti_assignment": True, "name": "Final"})
        assert (qa.engine, qa.quiz_id) == ("new", 600)

    def test_new_quiz_recognised_by_launch_url(self):
        """Without the flag, the quiz-lti launch URL still marks a New Quiz."""
        qa = QuizAssignment.from_api(10, {
            "id": 601, "name": "Final",
            "external_tool_tag_attributes": {"url": "https://x.quiz-lti-pdx-prod.instructure.com/lti/launch"},
        })
        assert qa.engine == "new"

    @pytest.mark.parametrize("payload", [
        {"id": 700, "name": "Essay", "submission_types": ["online_upload"]},
        {"id": 701, "name": "Other tool", "external_tool_tag_attributes": {"url": "https://turnitin.com"}},
        {"name": "No id", "quiz_id": 5},
    ])
    def test_non_quizzes_are_dropped(self, payload):
        """Plain assignments (and unreadable payloads) aren't quizzes."""
        assert QuizAssignment.from_api(10, payload) is None

    def test_only_student_overrides_are_kept(self):
        """Section/group overrides are counted, not kept; student overrides keep their dates."""
        qa = QuizAssignment.from_api(10, {
            "id": 500, "quiz_id": 77, "name": "Midterm", "only_visible_to_overrides": True,
            "overrides": [
                {"id": 1, "student_ids": [42, "43"], "due_at": "2026-03-05T04:59:00Z",
                 "lock_at": None, "unlock_at": "2026-03-01T05:00:00Z"},
                {"id": 2, "course_section_id": 9, "due_at": "2026-03-02T04:59:00Z"},
                {"id": 3, "student_ids": []},
            ],
        })
        assert qa.only_visible_to_overrides is True
        assert qa.other_override_count == 2
        [o] = qa.overrides
        assert o.student_ids == (42, 43)
        assert (o.due_at, o.unlock_at, o.lock_at) == ("2026-03-05T04:59:00Z", "2026-03-01T05:00:00Z", None)
        assert qa.override_student_ids == {42, 43}
        [sec] = qa.section_overrides
        assert (sec.section_id, sec.due_at) == (9, "2026-03-02T04:59:00Z")

    def test_section_and_course_overrides_keep_their_dates(self):
        """Section and course-wide overrides are kept with dates (inheriting absent ones); group ones aren't."""
        qa = QuizAssignment.from_api(10, {
            "id": 500, "quiz_id": 77, "name": "Q", "lock_at": "2026-03-09T04:59:00Z",
            "overrides": [
                {"id": 1, "course_section_id": "9", "due_at": "2026-03-02T04:59:00Z"},
                {"id": 2, "course_id": 10, "due_at": "2026-03-03T04:59:00Z", "lock_at": None},
                {"id": 3, "group_id": 4, "due_at": "2026-03-04T04:59:00Z"},
            ],
        })
        assert qa.other_override_count == 3
        assert qa.section_overrides == (
            SectionOverride(1, 9, "2026-03-02T04:59:00Z", None, "2026-03-09T04:59:00Z"),
            SectionOverride(2, None, "2026-03-03T04:59:00Z", None, None),
        )

    def test_override_without_a_date_key_keeps_everyones_date(self):
        """Canvas leaves out a date the override doesn't change: the student keeps everyone's."""
        qa = QuizAssignment.from_api(10, {
            "id": 500, "quiz_id": 77, "name": "Q",
            "due_at": "2026-03-01T04:59:00Z", "lock_at": "2026-03-02T04:59:00Z",
            "overrides": [{"id": 1, "student_ids": [42], "unlock_at": "2026-02-20T05:00:00Z"}],
        })
        [o] = qa.overrides
        assert (o.due_at, o.lock_at) == ("2026-03-01T04:59:00Z", "2026-03-02T04:59:00Z")
        assert compare_to_everyone(qa, o) == "same"

    def test_override_with_a_null_date_clears_it(self):
        """A date key that is present but null means the student has no such date."""
        qa = QuizAssignment.from_api(10, {
            "id": 500, "quiz_id": 77, "name": "Q", "lock_at": "2026-03-02T04:59:00Z",
            "overrides": [{"id": 1, "student_ids": [42], "due_at": None, "lock_at": None}],
        })
        assert qa.overrides[0].lock_at is None
        assert compare_to_everyone(qa, qa.overrides[0]) == "later"

    def test_list_from_api_keeps_only_quizzes(self):
        """list_from_api parses every quiz and drops the rest."""
        quizzes = QuizAssignment.list_from_api(10, [
            {"id": 500, "quiz_id": 77, "name": "Q"}, {"id": 501, "name": "Paper"},
            {"id": 600, "is_quiz_lti_assignment": True, "name": "NQ"},
        ])
        assert [q.quiz_id for q in quizzes] == [77, 600]


# ---------------------------------------------------------------------------
# compare_to_everyone
# ---------------------------------------------------------------------------

def _quiz(*, due="2026-03-01T04:59:00Z", lock="2026-03-02T04:59:00Z", only_visible=False, overrides=(), engine="classic", quiz_id=77, other=0, sections=()):
    """A quiz with everyone-dates and the given student (and section) overrides."""
    return QuizAssignment(
        course_id=10, assignment_id=500, quiz_id=quiz_id, engine=engine, title="Midterm",
        due_at=due, unlock_at=None, lock_at=lock, only_visible_to_overrides=only_visible,
        overrides=tuple(overrides), other_override_count=other + len(sections),
        section_overrides=tuple(sections),
    )


def _section(section_id, *, due=None, lock=None):
    """A section override (section_id None: course-wide) with the given dates."""
    return SectionOverride(override_id=9, section_id=section_id, due_at=due, unlock_at=None, lock_at=lock)


def _override(*students, due=None, lock=None, unlock=None):
    """A student override with the given dates."""
    return StudentOverride(override_id=1, student_ids=tuple(students), due_at=due, unlock_at=unlock, lock_at=lock)


class TestCompareToEveryone:
    """compare_to_everyone: does the override push dates later, earlier, or not at all?"""

    def test_later_due_date(self):
        """A later due date is an extension."""
        assert compare_to_everyone(_quiz(), _override(1, due="2026-03-05T04:59:00Z",
                                                      lock="2026-03-02T04:59:00Z")) == "later"

    def test_later_until_date_only(self):
        """Keeping the due date but closing later still counts as later."""
        assert compare_to_everyone(_quiz(), _override(1, due="2026-03-01T04:59:00Z",
                                                      lock="2026-03-09T04:59:00Z")) == "later"

    def test_no_until_date_for_the_student(self):
        """Everyone's quiz closes; the student's never does → later."""
        assert compare_to_everyone(_quiz(), _override(1, due="2026-03-01T04:59:00Z")) == "later"

    def test_earlier(self):
        """An override that only pulls dates in is reported as earlier."""
        assert compare_to_everyone(_quiz(), _override(1, due="2026-02-20T04:59:00Z",
                                                      lock="2026-02-21T04:59:00Z")) == "earlier"

    def test_same(self):
        """Identical dates → same."""
        assert compare_to_everyone(_quiz(), _override(1, due="2026-03-01T04:59:00Z",
                                                      lock="2026-03-02T04:59:00Z")) == "same"

    def test_seconds_apart_counts_as_same(self):
        """11:59:59 vs 11:59:00 is how Canvas stores the same "11:59 PM" two ways, not an extension."""
        quiz = _quiz(due="2026-12-10T04:59:00Z", lock="2026-12-10T04:59:00Z")
        assert compare_to_everyone(quiz, _override(1, due="2026-12-10T04:59:59Z",
                                                   lock="2026-12-10T04:59:59Z")) == "same"

    def test_one_minute_later_counts(self):
        """A full minute later is a real (if small) extension."""
        quiz = _quiz(due="2026-12-10T04:59:00Z", lock="2026-12-10T04:59:00Z")
        assert compare_to_everyone(quiz, _override(1, due="2026-12-10T05:00:00Z",
                                                   lock="2026-12-10T04:59:00Z")) == "later"

    def test_quiz_not_assigned_to_everyone(self):
        """With no everyone-dates to compare against, the answer is unknown."""
        assert compare_to_everyone(_quiz(only_visible=True), _override(1, due="2026-03-05T04:59:00Z")) is None

    def test_everyone_has_no_dates(self):
        """A student deadline on an undated quiz isn't an extension, and nothing else compares."""
        assert compare_to_everyone(_quiz(due=None, lock=None), _override(1, due="2026-03-05T04:59:00Z")) is None


# ---------------------------------------------------------------------------
# extension_rows
# ---------------------------------------------------------------------------

class TestExtensionRows:
    """extension_rows: one row per student per later-than-everyone student override."""

    def test_one_row_per_student(self):
        """An override naming two students gives two rows with the course/quiz context filled in."""
        quiz = _quiz(overrides=[_override(42, 43, due="2026-03-05T04:59:00Z", lock="2026-03-06T04:59:00Z")])
        rows = extension_rows([quiz], course=COURSE, engines=["classic"])
        assert [r.user_id for r in rows] == [42, 43]
        r = rows[0]
        assert r.accommodation_type == AccommodationType.DATE_EXTENSION
        assert r.has_accommodation is True
        assert (r.course_name, r.sis_course_id, r.quiz_title, r.enrollment_term_id) == (
            "Ethics", "202610-PHL-212-OL-C", "Midterm", 5)
        assert (r.quiz_due_at, r.quiz_lock_at) == ("2026-03-01T04:59:00Z", "2026-03-02T04:59:00Z")
        assert r.details == {
            "due_at": "2026-03-05T04:59:00Z", "unlock_at": None, "lock_at": "2026-03-06T04:59:00Z",
            "compared_to_everyone": "later", "compared_with": "everyone",
        }

    @pytest.mark.parametrize("override", [
        _override(42, due="2026-03-01T04:59:00Z", lock="2026-03-02T04:59:00Z"),
        _override(42, due="2026-02-25T04:59:00Z", lock="2026-02-26T04:59:00Z"),
    ], ids=["same", "earlier"])
    def test_overrides_that_do_not_extend_are_left_out(self, override):
        """Only overrides later than everyone else's dates are extensions."""
        assert extension_rows([_quiz(overrides=[override])], course=COURSE, engines=["classic"]) == []

    def test_student_only_quiz_is_left_out(self):
        """A quiz assigned to just this student (split or make-up copy) has nothing to extend."""
        quiz = _quiz(only_visible=True, overrides=[_override(42, due="2026-03-05T04:59:00Z")])
        assert extension_rows([quiz], course=COURSE, engines=["classic"]) == []

    def test_mixed_overrides_keep_only_the_later_one(self):
        """On one quiz, the later override is reported and the same-date one isn't."""
        quiz = _quiz(overrides=[
            _override(1, due="2026-03-05T04:59:00Z"),
            _override(2, due="2026-03-01T04:59:00Z", lock="2026-03-02T04:59:00Z"),
        ])
        assert [r.user_id for r in extension_rows([quiz], course=COURSE, engines=["classic"])] == [1]

    def test_quizzes_without_student_overrides_give_nothing(self):
        """No student override → no row (section overrides were already dropped at parse time)."""
        assert extension_rows([_quiz(other=2)], course=COURSE, engines=["classic"]) == []

    def test_engine_filter(self):
        """Only quizzes of the requested engines are reported."""
        quizzes = [_quiz(overrides=[_override(1)]), _quiz(engine="new", quiz_id=600, overrides=[_override(2)])]
        assert [r.user_id for r in extension_rows(quizzes, course=COURSE, engines=["new"])] == [2]

    def test_quiz_filter(self):
        """A quiz search keeps just that quiz."""
        quizzes = [_quiz(overrides=[_override(1)]), _quiz(quiz_id=78, overrides=[_override(2)])]
        assert [r.quiz_id for r in extension_rows(quizzes, course=COURSE, engines=["classic"], quiz_id=78)] == [78]

    def test_user_filter(self):
        """A user search keeps just the searched students."""
        quiz = _quiz(overrides=[_override(1, 2, 3)])
        assert [r.user_id for r in extension_rows([quiz], course=COURSE, engines=["classic"], user_ids={2})] == [2]

    def test_missing_course_still_builds_rows(self):
        """With no Course object the course fields stay empty instead of failing."""
        [row] = extension_rows([_quiz(overrides=[_override(1)])], course=None, engines=["classic"])
        assert row.course_name is None and row.course_id == 10



# ---------------------------------------------------------------------------
# Quizzes with dates set per section
# ---------------------------------------------------------------------------

SEC_A = _section(1, due="2026-03-01T04:59:00Z", lock="2026-03-02T04:59:00Z")
SEC_B = _section(2, due="2026-03-08T04:59:00Z", lock="2026-03-09T04:59:00Z")


class TestSectionDates:
    """A student's override is compared with their own section's dates, not everyone's."""

    def _rows(self, quiz, sections):
        return extension_rows([quiz], course=COURSE, engines=["classic"], sections_by_student=sections)

    def test_quiz_assigned_only_to_sections_is_reported(self):
        """Not assigned to Everyone, but the student's section has dates: the extension shows."""
        quiz = _quiz(only_visible=True, sections=[SEC_A, SEC_B], overrides=[
            _override(42, due="2026-03-05T04:59:00Z", lock="2026-03-06T04:59:00Z")])
        [row] = self._rows(quiz, {42: {1}})
        assert row.details["compared_with"] == "section"
        assert (row.quiz_due_at, row.quiz_lock_at) == (SEC_A.due_at, SEC_A.lock_at)

    def test_same_override_is_not_an_extension_in_a_later_section(self):
        """The same dates are earlier than section B's, so a section-B student isn't extended."""
        quiz = _quiz(only_visible=True, sections=[SEC_A, SEC_B], overrides=[
            _override(43, due="2026-03-05T04:59:00Z", lock="2026-03-06T04:59:00Z")])
        assert self._rows(quiz, {43: {2}}) == []

    def test_later_section_on_an_everyone_quiz_is_not_an_extension(self):
        """Assigned to Everyone, but the student's section already gets these later dates."""
        quiz = _quiz(sections=[SEC_B], overrides=[
            _override(43, due=SEC_B.due_at, lock=SEC_B.lock_at)])
        assert self._rows(quiz, {43: {2}}) == []
        # Without section data the same student would wrongly look extended.
        assert [r.user_id for r in self._rows(quiz, {})] == [43]

    def test_student_outside_the_sections_gets_everyones_dates(self):
        """On an Everyone quiz, a student in no section override is compared with everyone."""
        quiz = _quiz(sections=[SEC_B], overrides=[_override(44, due="2026-03-05T04:59:00Z")])
        [row] = self._rows(quiz, {44: {7}})
        assert row.details["compared_with"] == "everyone"

    def test_student_only_quiz_still_left_out(self):
        """Hidden from Everyone and no section reaches the student: a split or make-up copy."""
        quiz = _quiz(only_visible=True, sections=[SEC_A], overrides=[_override(45, due="2026-03-05T04:59:00Z")])
        assert self._rows(quiz, {45: {2}}) == []

    def test_two_sections_take_the_latest_dates(self):
        """A student in both sections gets the more lenient dates, as in Canvas."""
        quiz = _quiz(only_visible=True, sections=[SEC_A, SEC_B])
        usual = usual_dates(quiz, {1, 2})
        assert (usual.due_at, usual.lock_at, usual.source) == (SEC_B.due_at, SEC_B.lock_at, "section")

    def test_a_section_with_no_close_date_wins(self):
        """An unset until date is the most lenient of all."""
        quiz = _quiz(only_visible=True, sections=[SEC_A, _section(2, due=SEC_A.due_at)])
        assert usual_dates(quiz, {1, 2}).lock_at is None

    def test_course_wide_override_counts_as_everyone(self):
        """Newer "Assign to" can put Everyone in an override; students are compared with it."""
        quiz = _quiz(only_visible=True, due=None, lock=None, sections=[_section(None, due=SEC_A.due_at)],
                     overrides=[_override(46, due="2026-03-05T04:59:00Z")])
        assert compare_to_everyone(quiz, quiz.overrides[0]) == "later"
        [row] = self._rows(quiz, {})
        assert row.details["compared_with"] == "everyone"

    def test_needs_sections(self):
        """Section data is only fetched when a quiz has section dates."""
        assert needs_sections([_quiz(sections=[SEC_A])]) is True
        assert needs_sections([_quiz(sections=[_section(None)]), _quiz()]) is False


# ---------------------------------------------------------------------------
# CanvasRepo.list_quiz_assignments
# ---------------------------------------------------------------------------

class _RecordingClient:
    """Stands in for CanvasClient: records the request and returns one quiz."""

    def __init__(self):
        self.calls = []

    async def get_paginated_json(self, path, *, params=None):
        self.calls.append((path, params))
        return [{"id": 500, "quiz_id": 77, "name": "Q", "due_at": "2026-09-08T12:00:00Z"}]


async def test_repo_asks_canvas_for_everyones_own_dates():
    """Without override_assignment_dates=false Canvas returns override dates as the quiz's dates."""
    from tools.accommodations_audit.repos.canvas_repo import CanvasRepo

    client = _RecordingClient()
    [qa] = await CanvasRepo(client, account_id=1).list_quiz_assignments(course_id=10)
    path, params = client.calls[0]
    assert path == "/api/v1/courses/10/assignments"
    assert params["override_assignment_dates"] == "false"
    assert params["include[]"] == "overrides"
    assert qa.due_at == "2026-09-08T12:00:00Z"


class _EnrollmentClient:
    """Stands in for CanvasClient: returns a small course roster and counts calls."""

    def __init__(self):
        self.calls = 0

    async def get_paginated_json(self, path, *, params=None):
        self.calls += 1
        return [
            {"user_id": 1, "course_section_id": 11, "user": {"name": "Ann"}},
            {"user_id": 1, "course_section_id": 12, "user": {"name": "Ann"}},
            {"user_id": 2, "course_section_id": "11", "user": {"name": "Ben"}},
            {"user_id": 3, "user": {"name": "No section"}},
        ]


async def test_repo_student_sections_share_the_roster_call():
    """Sections come from the course enrollments, read once and shared with the roster."""
    from tools.accommodations_audit.repos.canvas_repo import CanvasRepo

    client = _EnrollmentClient()
    repo = CanvasRepo(client, account_id=1)
    assert await repo.list_student_sections(course_id=10) == {1: {11, 12}, 2: {11}}
    assert set(await repo.list_course_students(course_id=10)) == {1, 2, 3}
    assert client.calls == 1


class _SlowEnrollmentClient(_EnrollmentClient):
    """Like _EnrollmentClient, but each read takes a moment (and the first may fail)."""

    def __init__(self, fail_first=False):
        super().__init__()
        self.fail_first = fail_first

    async def get_paginated_json(self, path, *, params=None):
        import asyncio
        await asyncio.sleep(0.01)
        if self.fail_first and self.calls == 0:
            self.calls += 1
            raise RuntimeError("500")
        return await super().get_paginated_json(path, params=params)


async def test_repo_roster_read_is_shared_by_concurrent_callers():
    """Quizzes audited at the same time wait for one enrollments read rather than each sending one."""
    import asyncio
    from tools.accommodations_audit.repos.canvas_repo import CanvasRepo

    client = _SlowEnrollmentClient()
    repo = CanvasRepo(client, account_id=1)
    rosters = await asyncio.gather(*(repo.list_course_students(course_id=10) for _ in range(4)))
    assert all(set(r) == {1, 2, 3} for r in rosters)
    assert client.calls == 1


async def test_repo_failed_roster_read_is_retried_by_the_next_caller():
    """A failed read isn't kept: the next caller asks again."""
    import pytest
    from tools.accommodations_audit.repos.canvas_repo import CanvasRepo

    client = _SlowEnrollmentClient(fail_first=True)
    repo = CanvasRepo(client, account_id=1)
    with pytest.raises(RuntimeError):
        await repo.list_course_students(course_id=10)
    assert set(await repo.list_course_students(course_id=10)) == {1, 2, 3}
    assert client.calls == 2
