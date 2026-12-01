"""
Unit tests for how CanvasRepo reads New Quiz participants through its LTI source.

``CanvasRepo`` takes one ``new_quiz_client`` -- in production an
``LtiParticipantProvider`` (which builds and memoizes a per-course
``NewQuizClient``), in tests any object with an async
``list_participants(canvas_assignment_id=..., course_id=...)``. These tests
cover the repo side of that contract plus the provider's per-course reuse.
They replace an older suite written against a ``new_quiz_client_factory``
constructor argument that the code no longer has.
"""

from __future__ import annotations

import pytest

from elearning_shared.cache import SqliteCache
from elearning_shared.exceptions import (
    CanvasApiError, LtiError, LtiIdNotFoundError, RateLimitError,
)
from tools.accommodations_audit.lti_id_cache import LtiIdCache
from tools.accommodations_audit.lti_participants import LtiParticipantProvider
from tools.accommodations_audit.repos.canvas_repo import CanvasRepo
from tools.accommodations_audit.session import LtiSession


class _FakeParticipantSource:
    """Stand-in for LtiParticipantProvider: records calls and returns a fixed payload."""

    def __init__(self, participants_payload: list[dict] | None = None):
        """Remember the payload to hand back and start an empty call log."""
        self._payload = participants_payload or []
        self.calls: list[tuple[int, int | None]] = []

    async def list_participants(
        self, *, canvas_assignment_id: int, course_id: int | None = None
    ) -> list[dict]:
        """Record which quiz/course was asked for and return the canned payload."""
        self.calls.append((canvas_assignment_id, course_id))
        return self._payload


class _RaisingSource:
    """A participant source whose every call fails the way an expired LTI login does."""

    def __init__(self, message: str = "token expired mid-run"):
        """Remember the error text to raise."""
        self._message = message

    async def list_participants(self, **_kwargs) -> list[dict]:
        """Always raise an LtiError."""
        raise LtiError(self._message)


def _repo(**kwargs) -> CanvasRepo:
    """A CanvasRepo with no real Canvas client -- these tests never touch it."""
    return CanvasRepo(client=None, account_id=1, **kwargs)  # type: ignore[arg-type]


def _participant_payload(user_id=1, extra_time_seconds=600):
    """One raw LTI participant record with extra time enabled."""
    return {
        "id": 500,
        "user_id": user_id,
        "extra_attempts": 0,
        "enrollment": {
            "extra_time_enabled": True,
            "extra_time_in_seconds": extra_time_seconds,
        },
        "participant_sessions": [],
    }


class TestNoSourceConfigured:
    """CanvasRepo built without any LTI participant source."""

    async def test_new_quiz_returns_empty_list(self):
        """Without an LTI source, a New Quiz reads as having no participants."""
        repo = _repo()
        result = await repo.list_participants(course_id=1, quiz_id=100, engine="new")
        assert result == []

    async def test_warning_names_the_quiz_and_course(self):
        """The empty result is explained by a warning naming the quiz and course."""
        repo = _repo()
        await repo.list_participants(course_id=7, quiz_id=100, engine="new")
        assert len(repo.lti_warnings) == 1
        assert "100" in repo.lti_warnings[0]
        assert "course 7" in repo.lti_warnings[0]

    async def test_same_quiz_twice_warns_once(self):
        """Asking about the same quiz again doesn't add a duplicate warning."""
        repo = _repo()
        await repo.list_participants(course_id=1, quiz_id=100, engine="new")
        await repo.list_participants(course_id=1, quiz_id=100, engine="new")
        assert len(repo.lti_warnings) == 1


class TestClassicEngine:
    """Classic quizzes have no LTI participant data."""

    async def test_classic_engine_short_circuits(self):
        """A classic quiz returns [] without consulting the LTI source or warning."""
        source = _FakeParticipantSource([_participant_payload()])
        repo = _repo(new_quiz_client=source)
        result = await repo.list_participants(course_id=1, quiz_id=100, engine="classic")

        assert result == []
        assert source.calls == []
        assert repo.lti_warnings == []


class TestParticipantParsing:
    """The repo turns the source's raw dicts into Participant models."""

    async def test_payload_is_parsed_into_participant_models(self):
        """Raw participant dicts become Participant objects tagged with course and quiz."""
        source = _FakeParticipantSource([_participant_payload(user_id=42, extra_time_seconds=900)])
        repo = _repo(new_quiz_client=source)
        result = await repo.list_participants(course_id=7, quiz_id=100, engine="new")

        assert len(result) == 1
        p = result[0]
        assert p.user_id == 42
        assert p.course_id == 7
        assert p.quiz_id == 100
        assert p.extra_time_enabled is True
        assert p.extra_time_in_seconds == 900

    async def test_source_receives_quiz_and_course_ids(self):
        """The source is asked for the requested quiz and told which course it's in."""
        source = _FakeParticipantSource([])
        repo = _repo(new_quiz_client=source)
        await repo.list_participants(course_id=3, quiz_id=54321, engine="new")

        assert source.calls == [(54321, 3)]

    async def test_get_participant_finds_matching_user(self):
        """get_participant picks the one participant whose user_id matches."""
        source = _FakeParticipantSource([
            _participant_payload(user_id=1), _participant_payload(user_id=2),
        ])
        repo = _repo(new_quiz_client=source)
        p = await repo.get_participant(course_id=1, quiz_id=100, user_id=2, engine="new")
        assert p is not None and p.user_id == 2

    async def test_get_participant_missing_user_returns_none(self):
        """get_participant returns None when nobody in the list has that user_id."""
        source = _FakeParticipantSource([_participant_payload(user_id=1)])
        repo = _repo(new_quiz_client=source)
        assert await repo.get_participant(
            course_id=1, quiz_id=100, user_id=99, engine="new",
        ) is None


class TestLtiErrors:
    """LTI failures degrade to an empty list plus a visible warning."""

    async def test_lti_error_degrades_to_empty_list(self):
        """An LtiError from the source yields [] rather than aborting the audit."""
        repo = _repo(new_quiz_client=_RaisingSource())
        result = await repo.list_participants(course_id=1, quiz_id=100, engine="new")
        assert result == []

    async def test_lti_error_is_recorded_as_warning(self):
        """The LtiError's message is kept in lti_warnings so 'no rows' isn't silent."""
        repo = _repo(new_quiz_client=_RaisingSource("login failed"))
        await repo.list_participants(course_id=1, quiz_id=100, engine="new")
        assert len(repo.lti_warnings) == 1
        assert "login failed" in repo.lti_warnings[0]

    async def test_lti_id_not_found_is_an_lti_error(self):
        """A quiz whose LTI ID can't be discovered is also degraded, not raised."""
        class _NoId:
            """Source that can't find the quiz's LTI assignment ID."""

            async def list_participants(self, **_kwargs):
                """Raise the 'no LTI ID' error the real client raises."""
                raise LtiIdNotFoundError(100)

        repo = _repo(new_quiz_client=_NoId())
        assert await repo.list_participants(course_id=1, quiz_id=100, engine="new") == []
        assert repo.lti_warnings

    @pytest.mark.parametrize("exc", [
        CanvasApiError("LTI service request failed: HTTP 404", status_code=404),
        CanvasApiError("LTI service request failed: HTTP 503", status_code=503, is_transient=True),
        RateLimitError("LTI service rate limit exceeded"),
    ])
    async def test_other_new_quiz_http_errors_skip_only_that_quiz(self, exc):
        """A non-login HTTP error from the New Quiz service skips that quiz with a warning instead of failing the job."""
        class _HttpError:
            """Source whose request fails after the client's own retries."""

            async def list_participants(self, **_kwargs):
                """Raise the given HTTP error."""
                raise exc

        repo = _repo(new_quiz_client=_HttpError())
        assert await repo.list_participants(course_id=4, quiz_id=100, engine="new") == []
        assert len(repo.lti_warnings) == 1
        assert "100" in repo.lti_warnings[0] and "course 4" in repo.lti_warnings[0]


# ---------------------------------------------------------------------------
# LtiParticipantProvider per-course client reuse (what the old factory did)
# ---------------------------------------------------------------------------

@pytest.fixture
async def lti_cache(tmp_path):
    """An LtiIdCache backed by a throwaway SQLite file."""
    store = SqliteCache(tmp_path / "cache.db")
    yield LtiIdCache(store)
    await store.close()


class _NoNetworkHttp:
    """Placeholder http client; the tests stub NewQuizClient's fetch so it's never used."""


def _counting_session_factory(calls: list, lti_ids: dict[int, int]):
    """A session factory that records each (course, quiz ids) login and caches the LTI IDs."""
    async def factory(*, canvas_base_url, course_id, canvas_assignment_ids, lti_id_cache):
        """Pretend to log in: record the call and return a session for the requested quizzes."""
        calls.append((course_id, list(canvas_assignment_ids)))
        mapping = {i: lti_ids[i] for i in canvas_assignment_ids}
        await lti_id_cache.set_many(mapping)
        return LtiSession(access_token="tok", lti_id_by_canvas_id=mapping)
    return factory


@pytest.fixture
def no_network(monkeypatch):
    """Stub NewQuizClient's HTTP layer so participant fetches return [] offline."""
    async def _empty(self, path):
        """Return no participants for any LTI path."""
        return []

    monkeypatch.setattr(
        "tools.accommodations_audit.new_quiz_client.NewQuizClient._get_paginated", _empty,
    )


class TestProviderClientReuse:
    """The provider logs in once per course/quiz set and reuses the client afterwards."""

    async def test_same_quiz_twice_logs_in_once(self, lti_cache, no_network):
        """A second request for an already-mapped quiz reuses the course's client."""
        calls = []
        provider = LtiParticipantProvider(
            http=_NoNetworkHttp(), canvas_base_url="https://canvas.test",
            lti_id_cache=lti_cache, session_factory=_counting_session_factory(calls, {100: 9}),
        )
        await provider.list_participants(course_id=1, canvas_assignment_id=100)
        await provider.list_participants(course_id=1, canvas_assignment_id=100)
        assert calls == [(1, [100])]

    async def test_missing_lti_id_after_login_raises(self, lti_cache, no_network):
        """If the login didn't reveal the quiz's LTI ID, the provider raises LtiIdNotFoundError."""
        async def factory(*, canvas_base_url, course_id, canvas_assignment_ids, lti_id_cache):
            """Return a session with a token but no LTI ID mapping."""
            return LtiSession(access_token="tok", lti_id_by_canvas_id={})

        provider = LtiParticipantProvider(
            http=_NoNetworkHttp(), canvas_base_url="https://canvas.test",
            lti_id_cache=lti_cache, session_factory=factory,
        )
        with pytest.raises(LtiIdNotFoundError):
            await provider.list_participants(course_id=1, canvas_assignment_id=100)

    async def test_close_without_browser_is_a_noop(self, lti_cache):
        """close() is safe when a test-injected factory means no browser was opened."""
        provider = LtiParticipantProvider(
            http=_NoNetworkHttp(), canvas_base_url="x", lti_id_cache=lti_cache,
            session_factory=_counting_session_factory([], {}),
        )
        await provider.close()
