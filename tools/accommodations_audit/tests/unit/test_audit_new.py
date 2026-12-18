"""Smoke tests: auditing the New Quizzes sample data at course, term and quiz scope."""

import dataclasses

import pytest

from tools.accommodations_audit.models.canvas import Participant, Submission
from tools.accommodations_audit.service import AccommodationType

async def test_audit_course_new_specific_types_returns_rows(new_svc):
    """Auditing a New Quizzes course for chosen types returns only rows of those types."""
    rows = await new_svc.audit_course(
        course_id=12977,
        engine="new",
        accommodation_types=[
            AccommodationType.EXTRA_TIME,
            AccommodationType.SPELL_CHECK,
        ],
    )

    assert len(rows) > 0
    assert {row.accommodation_type for row in rows} <= {
        AccommodationType.EXTRA_TIME,
        AccommodationType.SPELL_CHECK,
    }

async def test_audit_course_new_all_types_returns_rows(new_svc):
    """Auditing a New Quizzes course for every type produces rows."""
    rows = await new_svc.audit_course(
        course_id=12977,
        engine="new",
    )

    assert len(rows) > 0

async def test_audit_term_new_all_types_returns_rows(new_svc):
    """Auditing a New Quizzes term for every type produces rows."""
    rows = await new_svc.audit_term(
        term_id=117,
        engine="new",
    )

    assert len(rows) > 0

async def test_audit_quiz_new_returns_rows(new_svc):
    """Auditing one New Quiz produces rows."""
    rows = await new_svc.audit_quiz(
        course_id=12977,
        quiz_id=189437,
        engine="new",
    )

    assert len(rows) > 0
    assert all(row.course_id == 12977 for row in rows)
    assert all(row.quiz_id == 189437 for row in rows)
    assert all(row.engine == "new" for row in rows)

async def test_extra_attempt_new_returns_a_row_per_student(new_svc):
    """EXTRA_ATTEMPT for new quizzes gives one per-student row (no item rows)."""
    rows = await new_svc.audit_quiz(
        course_id=12977,
        quiz_id=189437,
        engine="new",
        accommodation_types=[AccommodationType.EXTRA_ATTEMPT],
    )

    assert len(rows) > 0
    assert all(row.accommodation_type == AccommodationType.EXTRA_ATTEMPT for row in rows)
    assert all(row.user_id is not None for row in rows)
    assert all(row.item_id is None for row in rows)
    assert len({row.user_id for row in rows}) == len(rows)


def _participant(nq_user_id, extra_attempts=0, *, name=None, session=None, extra_seconds=0):
    """A New Quiz participant for quiz 189437. ``nq_user_id`` is the New Quiz service's own number."""
    return Participant(
        course_id=12977, quiz_id=189437, user_id=nq_user_id, engine="new",
        participant_id=nq_user_id + 1000, extra_attempts=extra_attempts,
        timer_multiplier_enabled=False, timer_multiplier_value=0.0,
        extra_time_enabled=extra_seconds > 0, extra_time_in_seconds=extra_seconds,
        participant_session_id=str(session) if session else "None",
        quiz_session_id=str(session + 1) if session else "None",
        full_name=name,
    )


def _new_submission(user_id, extra_attempts=0, *, session=None):
    """A Canvas submission (Canvas user ID) for New Quiz 189437, optionally naming its quiz session."""
    return Submission(
        user_id=user_id, course_id=12977, quiz_id=189437, engine="new",
        submission_id=user_id, attempt=1 if session else 0, extra_attempts=extra_attempts, extra_time=None,
        date="past", attempts_left=0,
        participant_session_id=str(session) if session else None,
        quiz_session_id=str(session + 1) if session else None,
    )


class TestNewQuizParticipants:
    """
    New Quiz participants carry the New Quiz service's own user numbers
    (live: participant 6507 was Canvas user 14091). They are translated to
    Canvas users by session, then by unique name, before any row is built.
    """

    @pytest.fixture
    def svc(self, new_svc, monkeypatch):
        """new_svc with controlled participants, submissions and course roster."""
        state = {"participants": [], "submissions": [], "roster": {}}

        async def list_participants(*, course_id, quiz_id, engine):
            """The test's participants."""
            return state["participants"]

        async def list_submissions(*, course_id, quiz_id, engine):
            """The test's submissions."""
            return state["submissions"]

        async def list_course_students(*, course_id):
            """The test's roster: Canvas user ID -> names."""
            return state["roster"]

        monkeypatch.setattr(new_svc.repo, "list_participants", list_participants)
        monkeypatch.setattr(new_svc.repo, "list_submissions", list_submissions)
        monkeypatch.setattr(new_svc.repo, "list_course_students", list_course_students)
        new_svc.repo.lti_warnings = []
        new_svc.state = state
        return new_svc

    async def _rows(self, svc, kind=AccommodationType.EXTRA_ATTEMPT):
        """{canvas user_id: (has_accommodation, details)} for the quiz."""
        rows = await svc.audit_quiz(course_id=12977, quiz_id=189437, engine="new", accommodation_types=[kind])
        return {r.user_id: (r.has_accommodation, r.details) for r in rows}

    async def test_session_links_participant_to_canvas_user(self, svc):
        """The live case: Moderate-page attempts on participant 6507 belong to Canvas user 14091."""
        svc.state["participants"] = [_participant(6507, 2, name="Jo Smith", session=283638)]
        svc.state["submissions"] = [_new_submission(14091, 0, session=283638)]
        assert await self._rows(svc) == {14091: (True, {"extra_attempts": 2})}

    async def test_name_links_a_student_who_has_not_started(self, svc):
        """No session yet: a unique roster name match (case/accent-insensitive) is used."""
        svc.state["participants"] = [_participant(6507, 1, name="José  Smith")]
        svc.state["roster"] = {14091: ["Jose Smith"], 15000: ["Al Doe"]}
        assert await self._rows(svc) == {14091: (True, {"extra_attempts": 1})}

    async def test_ambiguous_name_is_not_guessed(self, svc):
        """Two students with the same name: the participant is left out, with a warning."""
        svc.state["participants"] = [_participant(6507, 1, name="Jo Smith"), _participant(6508, name="Al Doe")]
        svc.state["roster"] = {14091: ["Jo Smith"], 14092: ["Jo Smith"], 15000: ["Al Doe"]}
        assert await self._rows(svc) == {15000: (False, {"extra_attempts": 0})}
        assert any("1 of 2" in w for w in svc.repo.lti_warnings)

    async def test_session_match_wins_over_name(self, svc):
        """A session-matched student isn't also handed to a same-named participant."""
        svc.state["participants"] = [
            _participant(1, 2, name="Jo Smith", session=500),
            _participant(2, 3, name="Jo Smith"),
        ]
        svc.state["submissions"] = [_new_submission(14091, session=500)]
        svc.state["roster"] = {14091: ["Jo Smith"]}
        assert await self._rows(svc) == {14091: (True, {"extra_attempts": 2})}

    async def test_new_quiz_numbers_never_become_canvas_ids(self, svc):
        """An unmatched participant is dropped, not reported as Canvas user 6507."""
        svc.state["participants"] = [_participant(6507, 2, name="Nobody Here")]
        svc.state["roster"] = {14091: ["Jo Smith"]}
        assert 6507 not in await self._rows(svc)

    async def test_no_warning_when_nobody_on_the_quiz_matches(self, svc):
        """A copy assigned to one student lists the whole course; none matching isn't worth a warning."""
        svc.state["participants"] = [_participant(1, name="A"), _participant(2, name="B")]
        await self._rows(svc)
        assert svc.repo.lti_warnings == []

    async def test_later_session_links_a_student_with_several_attempts(self, svc):
        """The submission names the latest session; a participant's later sessions are tried too."""
        svc.state["participants"] = [dataclasses.replace(
            _participant(6507, 2, name="Jo Smith", session=100),
            sessions=(("100", "101"), ("200", "201")),
        )]
        svc.state["submissions"] = [_new_submission(14091, session=200)]
        svc.state["roster"] = {14091: ["Jo Smith"], 14092: ["Jo Smith"]}  # the name alone can't decide
        assert await self._rows(svc) == {14091: (True, {"extra_attempts": 2})}
        assert svc.repo.lti_warnings == []

    async def test_warns_when_dropped_participants_have_attempts(self, svc):
        """Nobody matches, but one unmatched participant has attempts: that loss is reported."""
        svc.state["participants"] = [_participant(1, 2, name="A"), _participant(2, name="B")]
        svc.state["roster"] = {14091: ["Jo Smith"]}
        await self._rows(svc)
        [msg] = svc.repo.lti_warnings
        assert "2 of 2" in msg and "1 of them with extra time or attempts" in msg
        assert "roster came back empty" not in msg

    async def test_warning_names_an_empty_roster(self, svc):
        """With no roster at all, the warning says so: names had nothing to match."""
        svc.state["participants"] = [_participant(1, name="A", extra_seconds=600)]
        await self._rows(svc, AccommodationType.EXTRA_TIME)
        [msg] = svc.repo.lti_warnings
        assert "roster came back empty" in msg

    async def test_larger_of_participant_and_submission_wins(self, svc):
        """If the submission records more extra attempts than the participant, that's used."""
        svc.state["participants"] = [_participant(6507, 1, session=7)]
        svc.state["submissions"] = [_new_submission(14091, 3, session=7)]
        assert await self._rows(svc) == {14091: (True, {"extra_attempts": 3})}

    async def test_submission_without_participant_still_counts(self, svc):
        """A Canvas submission with no matched participant is still checked for attempts."""
        svc.state["participants"] = [_participant(6507, 0, session=7)]
        svc.state["submissions"] = [_new_submission(14091, 0, session=7), _new_submission(15000, 2)]
        assert await self._rows(svc) == {14091: (False, {"extra_attempts": 0}), 15000: (True, {"extra_attempts": 2})}

    async def test_falls_back_to_submissions_without_lti_data(self, svc):
        """With no participant data (no login), submissions alone are used, as before."""
        svc.state["submissions"] = [_new_submission(1, 2), _new_submission(2, 0)]
        assert await self._rows(svc) == {1: (True, {"extra_attempts": 2}), 2: (False, {"extra_attempts": 0})}

    async def test_extra_time_rows_use_the_canvas_user(self, svc):
        """The same translation applies to New Quiz extra time (the CAS comparison)."""
        svc.state["participants"] = [_participant(6507, name="Jo Smith", session=9, extra_seconds=600)]
        svc.state["submissions"] = [_new_submission(14091, session=9)]
        rows = await self._rows(svc, AccommodationType.EXTRA_TIME)
        assert list(rows) == [14091]
        assert rows[14091][0] is True


async def test_extra_time_new_uses_participants(new_svc):
    """
    EXTRA_TIME for new quizzes reads from participants (LTI data).
    The JSON fixture includes participants so this produces rows.
    In production without the LTI client, this returns zero rows.
    """
    rows = await new_svc.audit_quiz(
        course_id=12977,
        quiz_id=189437,
        engine="new",
        accommodation_types=[AccommodationType.EXTRA_TIME],
    )

    assert len(rows) > 0
    assert all(row.accommodation_type == AccommodationType.EXTRA_TIME for row in rows)
    assert all(row.user_id is not None for row in rows)

async def test_extra_attempt_and_extra_time_produce_independent_rows(new_svc):
    """EXTRA_TIME and EXTRA_ATTEMPT can be requested together and produce separate row sets."""
    rows = await new_svc.audit_quiz(
        course_id=12977,
        quiz_id=189437,
        engine="new",
        accommodation_types=[
            AccommodationType.EXTRA_TIME,
            AccommodationType.EXTRA_ATTEMPT,
        ],
    )

    extra_time_rows = [r for r in rows if r.accommodation_type == AccommodationType.EXTRA_TIME]
    extra_attempt_rows = [r for r in rows if r.accommodation_type == AccommodationType.EXTRA_ATTEMPT]

    assert len(extra_time_rows) > 0
    assert len(extra_attempt_rows) > 0
    # They come from different sources so counts may differ
    assert len(extra_time_rows) != 0
    assert len(extra_attempt_rows) != 0



def test_participant_keeps_every_session():
    """Each attempt has its own session; all of them are kept, the first stays the default."""
    p = Participant.from_api(12977, 189437, "new", {
        "id": 1, "user_id": 6507, "extra_attempts": 1,
        "participant_sessions": [
            {"id": 100, "quiz_api_quiz_session_id": 101},
            {"id": 200, "quiz_api_quiz_session_id": 201},
        ],
    })
    assert p.sessions == (("100", "101"), ("200", "201"))
    assert p.session_key == ("100", "101")
    assert p.session_keys == p.sessions


async def test_questions_fetched_only_for_spell_check(new_svc, monkeypatch):
    """Extra time / attempts never read a New Quiz's questions; spell check does."""
    calls = []

    async def list_items(*, course_id, quiz_id, engine):
        """Record the call."""
        calls.append(quiz_id)
        return []

    monkeypatch.setattr(new_svc.repo, "list_items", list_items)
    for kind in (AccommodationType.EXTRA_ATTEMPT, AccommodationType.EXTRA_TIME):
        await new_svc.audit_quiz(course_id=12977, quiz_id=189437, engine="new", accommodation_types=[kind])
    assert calls == []
    await new_svc.audit_quiz(course_id=12977, quiz_id=189437, engine="new",
                             accommodation_types=[AccommodationType.SPELL_CHECK])
    assert calls == [189437]
