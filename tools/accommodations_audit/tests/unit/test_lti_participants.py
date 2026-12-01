"""LtiParticipantProvider + CanvasRepo participant wiring (offline, no Playwright)."""

import json
from pathlib import Path

import httpx
import pytest

from elearning_shared.cache import SqliteCache
from elearning_shared.exceptions import LtiSessionError
from tools.accommodations_audit.lti_id_cache import LtiIdCache
from tools.accommodations_audit.lti_participants import LtiParticipantProvider
from tools.accommodations_audit.models.canvas import Participant
from tools.accommodations_audit.repos.canvas_repo import CanvasRepo
from tools.accommodations_audit.session import LtiSession

DUMPS = Path(__file__).resolve().parents[2] / "dumps"
LTI_HOST = "https://example.quiz-lti-pdx-prod.instructure.com"


def _participants_payload():
    """The sample LTI participants payload from dumps/participants.json."""
    return json.loads((DUMPS / "participants.json").read_text())


@pytest.fixture
def http():
    """An httpx client whose every request returns the sample participants, logging URL and auth header."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Log the request and return the sample participants."""
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json=_participants_payload())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


@pytest.fixture
async def cache(tmp_path):
    """An LtiIdCache over a temp SQLite store."""
    store = SqliteCache(tmp_path / "cache.db")
    yield LtiIdCache(store)
    await store.close()


def _factory(calls, lti_ids):
    """A session factory that records each login and maps quiz IDs using *lti_ids*."""
    async def factory(*, canvas_base_url, course_id, canvas_assignment_ids, lti_id_cache):
        """Pretend to log in: record the call, cache the IDs, return a session."""
        calls.append((course_id, list(canvas_assignment_ids)))
        mapping = {i: lti_ids[i] for i in canvas_assignment_ids}
        await lti_id_cache.set_many(mapping)
        return LtiSession(access_token="tok", lti_id_by_canvas_id=mapping)
    return factory


async def test_fetches_participants_and_shares_token_across_courses(http, cache):
    """Participants are fetched, and a second course reuses the token without another login."""
    calls = []
    provider = LtiParticipantProvider(
        http=http, canvas_base_url="https://canvas.test", lti_id_cache=cache,
        session_factory=_factory(calls, {228448: 10199, 300: 10200}),
    )
    # Prime the cache for the second quiz so only the token is shared.
    await cache.set(300, 10200)

    got = await provider.list_participants(course_id=15435, canvas_assignment_id=228448)
    assert len(got) == 21
    assert calls == [(15435, [228448])]

    # Different course, quiz already in the LTI-ID cache, token still fresh -> no browser.
    await provider.list_participants(course_id=999, canvas_assignment_id=300)
    assert len(calls) == 1
    assert http.seen[-1][0].startswith(f"{LTI_HOST}/api/assignments/10200/participants")
    assert http.seen[-1][1] == "Bearer tok"


async def test_uncached_quiz_triggers_a_new_session(http, cache):
    """A new quiz in the same course triggers a login covering both quizzes."""
    calls = []
    provider = LtiParticipantProvider(
        http=http, canvas_base_url="https://canvas.test", lti_id_cache=cache,
        session_factory=_factory(calls, {1: 11, 2: 22}),
    )
    await provider.list_participants(course_id=5, canvas_assignment_id=1)
    await provider.list_participants(course_id=5, canvas_assignment_id=2)
    assert [c[0] for c in calls] == [5, 5]
    assert calls[1][1] == [1, 2]  # re-acquired with both IDs for that course


async def test_requires_course_id(http, cache):
    """The provider refuses a request without a course ID."""
    provider = LtiParticipantProvider(http=http, canvas_base_url="x", lti_id_cache=cache)
    with pytest.raises(ValueError):
        await provider.list_participants(canvas_assignment_id=1)


async def test_repo_reports_missing_lti_instead_of_silently_returning_nothing():
    """With no LTI source, CanvasRepo warns instead of silently returning nothing."""
    repo = CanvasRepo(client=object(), account_id=1)  # no new_quiz_client
    assert await repo.list_participants(course_id=15435, quiz_id=228448, engine="new") == []
    assert len(repo.lti_warnings) == 1
    assert "228448" in repo.lti_warnings[0]


async def test_repo_reports_lti_failure():
    """An LTI login failure is recorded as a warning on the repo."""
    class Boom:
        """Participant source whose login always fails."""
        async def list_participants(self, **kw):
            """Raise an LtiSessionError."""
            raise LtiSessionError("login failed")

    repo = CanvasRepo(client=object(), account_id=1, new_quiz_client=Boom())
    assert await repo.list_participants(course_id=1, quiz_id=2, engine="new") == []
    assert "login failed" in repo.lti_warnings[0]


def test_timer_multiplier_participant_parses_as_two_x():
    """A participant with a 2x timer multiplier parses with multiplier 2.0."""
    parsed = Participant.list_from_api(
        course_id=15435, quiz_id=228448, engine="new", payload=_participants_payload(),
    )
    doubled = [p for p in parsed if p.timer_multiplier_enabled and p.timer_multiplier_value == 2.0]
    assert doubled, "dump contains a student with a 2x timer multiplier"


async def test_lti_browser_visits_only_uncached_quizzes_and_reuses_token(cache):
    """The browser only visits quizzes it hasn't cached and reuses its token."""
    from tools.accommodations_audit.lti_browser import LtiBrowser

    browser = LtiBrowser(); browser.RETRY_BASE_DELAY = 0
    visits = []

    def fake_visit(canvas_base_url, course_id, assignment_ids):
        """Record the visit and return made-up LTI IDs and a token."""
        visits.append((course_id, list(assignment_ids)))
        return {i: i + 1000 for i in assignment_ids}, "tok-1"

    browser._visit_sync = fake_visit
    try:
        kw = dict(canvas_base_url="x", lti_id_cache=cache)
        s1 = await browser.acquire_session(course_id=1, canvas_assignment_ids=[10], **kw)
        assert s1.access_token == "tok-1" and s1.lti_id_by_canvas_id == {10: 1010}

        # Same quiz again: cached ID + known token -> no browser visit at all.
        await browser.acquire_session(course_id=1, canvas_assignment_ids=[10], **kw)
        # New quiz in another course: exactly one visit, for that quiz only.
        s3 = await browser.acquire_session(course_id=2, canvas_assignment_ids=[20], **kw)
        assert visits == [(1, [10]), (2, [20])]
        assert s3.access_token == "tok-1"
    finally:
        await browser.close()


async def test_lti_browser_raises_when_no_token_found(cache):
    """A visit that finds IDs but no token raises LtiSessionError."""
    from tools.accommodations_audit.lti_browser import LtiBrowser

    browser = LtiBrowser(); browser.RETRY_BASE_DELAY = 0
    browser._visit_sync = lambda *a: ({5: 55}, None)
    try:
        with pytest.raises(LtiSessionError):
            await browser.acquire_session(
                canvas_base_url="x", course_id=1, canvas_assignment_ids=[5], lti_id_cache=cache,
            )
    finally:
        await browser.close()


async def test_lti_browser_retries_with_fresh_login_then_succeeds(cache):
    """Failed visits are retried with a fresh login until one yields a token."""
    from tools.accommodations_audit.lti_browser import LtiBrowser

    browser = LtiBrowser()
    browser.RETRY_BASE_DELAY = 0
    resets = []
    browser._close_sync = lambda: resets.append(1)
    attempts = []

    def flaky_visit(canvas_base_url, course_id, ids):
        """Fail twice, then return an ID and token."""
        attempts.append(list(ids))
        if len(attempts) < 3:
            return {}, None            # launch didn't fire / stale login
        return {i: 77 for i in ids}, "tok"

    browser._visit_sync = flaky_visit
    session = await browser.acquire_session(
        canvas_base_url="x", course_id=1, canvas_assignment_ids=[9], lti_id_cache=cache,
    )
    assert len(attempts) == 3 and len(resets) == 2
    assert session.access_token == "tok" and session.lti_id_by_canvas_id == {9: 77}
    await browser.close()


async def test_lti_browser_gives_up_after_max_attempts(cache):
    """The browser stops after MAX_ATTEMPTS failed visits."""
    from tools.accommodations_audit.lti_browser import LtiBrowser

    browser = LtiBrowser()
    browser.RETRY_BASE_DELAY = 0
    browser._close_sync = lambda: None
    n = []
    browser._visit_sync = lambda *a: (n.append(1), ({}, None))[1]
    with pytest.raises(LtiSessionError):
        await browser.acquire_session(
            canvas_base_url="x", course_id=1, canvas_assignment_ids=[9], lti_id_cache=cache,
        )
    assert len(n) == LtiBrowser.MAX_ATTEMPTS
    await browser.close()


async def test_401_renews_once_and_other_courses_reuse_the_new_token(cache):
    """A 401 renews the token once, and later courses use the renewed token."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Reject the old token with 401, accept any other."""
        auth = request.headers["authorization"]
        seen.append(auth)
        if auth == "Bearer old":
            return httpx.Response(401)
        return httpx.Response(200, json=_participants_payload())

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    calls = []
    issued = []

    async def factory(*, canvas_base_url, course_id, canvas_assignment_ids, lti_id_cache):
        """Issue an 'old' token first, then 'new' ones."""
        calls.append(course_id)
        mapping = {i: 500 + i for i in canvas_assignment_ids}
        await lti_id_cache.set_many(mapping)
        issued.append(1)
        # first login hands out a token that is then rejected; every later one is valid
        return LtiSession(access_token="old" if len(issued) == 1 else "new",
                          lti_id_by_canvas_id=mapping)

    provider = LtiParticipantProvider(
        http=http, canvas_base_url="https://canvas.test", lti_id_cache=cache,
        session_factory=factory,
    )
    await provider.list_participants(course_id=1, canvas_assignment_id=1)   # old -> 401 -> renew
    assert calls == [1, 1] and seen == ["Bearer old", "Bearer new"]

    # Second course: shared token is already the renewed one; ID uncached -> factory
    # runs for discovery but the new token is what gets used (no extra 401).
    await provider.list_participants(course_id=2, canvas_assignment_id=2)
    assert seen[-1] == "Bearer new"


class _FakeRequest:
    """Minimal Playwright request: a URL and headers."""
    def __init__(self, url, headers=None):
        """Store the URL and headers."""
        self.url, self.headers = url, headers or {}


class _FakeResponse:
    """Minimal Playwright response: URL, status and body text."""
    def __init__(self, url, status=200, body=""):
        """Store the URL, status and body."""
        self.url, self.status, self._body = url, status, body

    def text(self):
        """Return the body text."""
        return self._body


class _FakePage:
    """Plays back what the live log showed: native launch + API calls, no /lti/launch."""

    def __init__(self, events, final_url):
        """Remember the events to replay and the URL to end on."""
        self._events, self.url, self._h = events, "about:blank", {}
        self._final = final_url

    def on(self, name, fn):
        """Register a request/response listener."""
        self._h[name] = fn

    def remove_listener(self, name, fn):
        """Unregister a listener."""
        self._h.pop(name, None)

    def goto(self, url, **kw):
        """Replay the recorded network events to the listeners, then land on the final URL."""
        for kind, obj in self._events:
            self._h[kind](obj)
        self.url = self._final

    def close(self):
        """Nothing to close."""
        pass


class _FakeContext:
    """Minimal browser context that hands out one fake page."""
    def __init__(self, page):
        """Remember the page to hand out."""
        self._page = page

    def new_page(self):
        """Return the fake page."""
        return self._page


LTI = "https://example.quiz-lti-pdx-prod.instructure.com"


def test_extracts_token_and_lti_id_from_native_launch_flow():
    """The token and LTI ID are read from the API calls the launched quiz page makes."""
    from tools.accommodations_audit.session import _extract_from_assignment_page

    page = _FakePage(
        events=[
            ("response", _FakeResponse(f"{LTI}/api/native/launch", body="{}")),
            ("request", _FakeRequest(f"{LTI}/api/oauth/token/info", {"authorization": "Bearer abc123tokenvalue"})),
            ("request", _FakeRequest(f"{LTI}/api/assignments/13109", {"authorization": "Bearer abc123tokenvalue"})),
        ],
        final_url="https://canvas.test/courses/15260/assignments/220805/build/13109?display=full_width_with_nav",
    )
    lti_id, token = _extract_from_assignment_page(
        context=_FakeContext(page), canvas_base_url="https://canvas.test",
        course_id=15260, canvas_assignment_id=220805, token_only=False,
    )
    assert (lti_id, token) == (13109, "abc123tokenvalue")


def test_lti_id_falls_back_to_final_url_when_no_api_call_seen():
    """Without an assignment API call, the LTI ID is taken from the final page URL."""
    from tools.accommodations_audit.session import _extract_from_assignment_page

    page = _FakePage(
        events=[("request", _FakeRequest(f"{LTI}/api/features", {"authorization": "Bearer zzzzzzzzzz"}))],
        final_url="https://canvas.test/courses/1/assignments/2/build/777",
    )
    assert _extract_from_assignment_page(
        context=_FakeContext(page), canvas_base_url="https://canvas.test",
        course_id=1, canvas_assignment_id=2, token_only=False,
    ) == (777, "zzzzzzzzzz")


async def test_lti_browser_fails_fast_after_token_failure(cache):
    """After one run fails to get a token, later quizzes fail immediately without logging in again."""
    from tools.accommodations_audit.lti_browser import LtiBrowser

    browser = LtiBrowser()
    browser.RETRY_BASE_DELAY = 0
    n = []
    browser._visit_sync = lambda *a: (n.append(1), ({}, None))[1]
    kw = dict(canvas_base_url="x", lti_id_cache=cache)
    with pytest.raises(LtiSessionError):
        await browser.acquire_session(course_id=1, canvas_assignment_ids=[1], **kw)
    visits_after_first = len(n)
    with pytest.raises(LtiSessionError):
        await browser.acquire_session(course_id=2, canvas_assignment_ids=[2], **kw)
    assert len(n) == visits_after_first      # no further login cycles this run
    await browser.close()
