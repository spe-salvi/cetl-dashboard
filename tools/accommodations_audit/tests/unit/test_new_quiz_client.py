"""
Unit tests for NewQuizClient: paging, 401 token refresh, and error mapping.

The LTI service is faked with ``httpx.MockTransport``, so nothing leaves the
machine. Retry backoff is forced to zero so the transient-error tests are fast.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.exceptions import (
    CanvasApiError,
    LtiIdNotFoundError,
    LtiSessionError,
    RateLimitError,
)
from tools.accommodations_audit.new_quiz_client import NewQuizClient
from tools.accommodations_audit.session import LtiSession

LTI = "https://example.quiz-lti-pdx-prod.instructure.com"


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    """Make @retryable sleep 0 seconds between attempts."""
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


def _client(handler, *, refresher=None, mapping=None, token="tok") -> NewQuizClient:
    """A NewQuizClient bound to course 1 whose HTTP traffic goes to *handler*."""
    return NewQuizClient(
        session=LtiSession(
            access_token=token,
            lti_id_by_canvas_id={100: 9} if mapping is None else mapping,
        ),
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        canvas_base_url="https://canvas.test",
        course_id=1,
        lti_id_cache=None,  # only used by the built-in refresher, which these tests replace
        session_refresher=refresher,
    )


async def test_unknown_assignment_raises_lti_id_not_found():
    """Asking for a quiz with no LTI ID mapping raises LtiIdNotFoundError before any HTTP call."""
    calls = []
    client = _client(lambda r: calls.append(r) or httpx.Response(200, json=[]))
    with pytest.raises(LtiIdNotFoundError):
        await client.list_participants(canvas_assignment_id=555)
    assert calls == []


async def test_requests_participants_by_lti_id_with_bearer_token():
    """The Canvas quiz ID is translated to its LTI ID and sent with the session's token."""
    seen = []

    def handler(request):
        """Record the URL and auth header, return one participant."""
        seen.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(200, json=[{"user_id": 1}])

    result = await _client(handler).list_participants(canvas_assignment_id=100)
    assert result == [{"user_id": 1}]
    assert seen == [("/api/assignments/9/participants", "Bearer tok")]


async def test_follows_link_header_across_pages():
    """Participants from every page are concatenated by following rel="next" links."""
    def handler(request):
        """Serve two pages linked by a Link header."""
        if "page=2" in str(request.url):
            return httpx.Response(200, json=[{"user_id": 2}])
        return httpx.Response(
            200, json=[{"user_id": 1}],
            headers={"link": f'<{LTI}/api/assignments/9/participants?page=2>; rel="next"'},
        )

    result = await _client(handler).list_participants(canvas_assignment_id=100)
    assert [p["user_id"] for p in result] == [1, 2]


async def test_dict_wrapped_payload_is_unwrapped():
    """A response shaped like {"participants": [...]} yields the inner list."""
    client = _client(lambda r: httpx.Response(200, json={"participants": [{"user_id": 5}]}))
    assert await client.list_participants(canvas_assignment_id=100) == [{"user_id": 5}]


async def test_401_refreshes_session_and_retries_once():
    """A 401 calls the session refresher and retries the request with the new token."""
    refreshed = []

    async def refresher(course_id, ids, stale_token):
        """Hand back a session with a new token for the same quiz mapping."""
        refreshed.append((course_id, ids, stale_token))
        return LtiSession(access_token="new", lti_id_by_canvas_id={100: 9})

    def handler(request):
        """Reject the old token, accept the new one."""
        if request.headers["authorization"] == "Bearer tok":
            return httpx.Response(401)
        return httpx.Response(200, json=[{"user_id": 1}])

    result = await _client(handler, refresher=refresher).list_participants(canvas_assignment_id=100)
    assert result == [{"user_id": 1}]
    assert refreshed == [(1, [100], "tok")]


async def test_second_401_after_refresh_raises_session_error():
    """If the refreshed token is also rejected, LtiSessionError is raised instead of looping."""
    async def refresher(course_id, ids, stale_token):
        """Return a session whose token the fake server also rejects."""
        return LtiSession(access_token="still-bad", lti_id_by_canvas_id={100: 9})

    client = _client(lambda r: httpx.Response(401), refresher=refresher)
    with pytest.raises(LtiSessionError):
        await client.list_participants(canvas_assignment_id=100)


async def test_429_raises_rate_limit_error():
    """A persistent 429 surfaces as RateLimitError (regression: used to be a TypeError)."""
    client = _client(lambda r: httpx.Response(429))
    with pytest.raises(RateLimitError):
        await client.list_participants(canvas_assignment_id=100)


async def test_404_raises_non_transient_canvas_api_error_without_retrying():
    """A 404 raises CanvasApiError with the status code, after a single attempt."""
    calls = []
    client = _client(lambda r: calls.append(1) or httpx.Response(404))
    with pytest.raises(CanvasApiError) as info:
        await client.list_participants(canvas_assignment_id=100)
    assert info.value.status_code == 404
    assert info.value.is_transient is False
    assert len(calls) == 1


async def test_500_is_retried_then_succeeds():
    """A 5xx is treated as transient: the request is retried and can recover."""
    calls = []

    def handler(request):
        """Fail once with 503, then succeed."""
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=[{"user_id": 1}])

    result = await _client(handler).list_participants(canvas_assignment_id=100)
    assert result == [{"user_id": 1}]
    assert len(calls) == 2


async def test_network_error_is_retried_then_succeeds():
    """A connection failure is retried rather than failing the quiz immediately."""
    calls = []

    def handler(request):
        """Drop the connection once, then succeed."""
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=[])

    assert await _client(handler).list_participants(canvas_assignment_id=100) == []
    assert len(calls) == 2


async def test_refresh_without_known_ids_raises_session_error():
    """Refreshing a session that maps no quizzes can't pick a page to log in on, so it fails clearly."""
    client = _client(lambda r: httpx.Response(200, json=[]), mapping={})
    with pytest.raises(LtiSessionError):
        await client._refresh_session()


def test_next_link_parses_rel_next_only():
    """_next_link returns the rel="next" URL and ignores other rels or an empty header."""
    header = '<https://x/a?page=1>; rel="prev", <https://x/a?page=3>; rel="next"'
    assert NewQuizClient._next_link(header) == "https://x/a?page=3"
    assert NewQuizClient._next_link('<https://x/a>; rel="last"') is None
    assert NewQuizClient._next_link("") is None
