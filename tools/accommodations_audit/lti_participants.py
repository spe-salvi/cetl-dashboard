"""
Multi-course LTI participant source for New Quiz audits.

WHY THIS EXISTS
---------------
New Quizzes keep per-student accommodations (timer multiplier, extra
time) only in the New Quiz LTI service's ``participants`` data -- the
Canvas REST API does not expose them. ``NewQuizClient`` fetches that
data, but it is bound to ONE course (its session's LTI-ID map and its
token-refresh navigation both assume a single ``course_id``), while an
audit can span a whole term. ``LtiParticipantProvider`` is the piece
that makes it work across many courses:

  - one shared Bearer token (the token is account-scoped and reusable,
    so a Playwright login happens once per run, not once per course);
  - one lazily-built ``NewQuizClient`` per course, each holding only
    that course's LTI-ID mappings;
  - LTI IDs come from the persistent ``LtiIdCache`` first; Playwright
    only runs for quizzes it has never seen.

Before this module existed, nothing in the dashboard built a
``NewQuizClient`` at all, so ``CanvasRepo.list_participants`` returned
``[]`` for every New Quiz and the audit silently reported zero rows for
the "new" engine.

The provider is duck-compatible with ``NewQuizClient.list_participants``
(``CanvasRepo`` calls it with ``course_id`` and ``canvas_assignment_id``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

import httpx

from elearning_shared.exceptions import LtiIdNotFoundError
from tools.accommodations_audit.lti_id_cache import LtiIdCache
from tools.accommodations_audit.new_quiz_client import NewQuizClient
from tools.accommodations_audit.lti_browser import LtiBrowser
from tools.accommodations_audit.session import LtiSession

logger = logging.getLogger(__name__)

SessionFactory = Callable[..., Awaitable[LtiSession]]


class LtiParticipantProvider:
    """Fetch New Quiz participants for any course, sharing one LTI token."""

    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        canvas_base_url: str,
        lti_id_cache: LtiIdCache,
        session_factory: SessionFactory | None = None,
    ) -> None:
        """
        Remember the shared HTTP pool and LTI ID cache. Without a
        ``session_factory`` a real ``LtiBrowser`` is created (but not
        launched until the first quiz needs it).
        """
        self._http = http
        self._canvas_base_url = canvas_base_url
        self._cache = lti_id_cache
        # Default: one long-lived logged-in browser for the whole run (login +
        # MFA once, one page visit per new quiz). Tests inject a fake factory.
        self._browser: LtiBrowser | None = None
        if session_factory is None:
            self._browser = LtiBrowser()
            session_factory = self._browser.acquire_session
        self._session_factory = session_factory
        self._token_session: LtiSession | None = None  # carries the shared token
        self._clients: dict[int, NewQuizClient] = {}
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        """Close the shared browser, if this provider opened one."""
        if self._browser is not None:
            await self._browser.close()

    async def list_participants(
        self, *, canvas_assignment_id: int, course_id: int | None = None
    ) -> list[dict]:
        """
        Raw LTI participant records for one New Quiz. Called by
        ``CanvasRepo.list_participants``; finds or builds the course's
        ``NewQuizClient`` first.
        """
        if course_id is None:
            raise ValueError("LtiParticipantProvider.list_participants requires course_id.")
        client = await self._client_for(course_id, canvas_assignment_id)
        return await client.list_participants(canvas_assignment_id=canvas_assignment_id)

    async def _client_for(self, course_id: int, assignment_id: int) -> NewQuizClient:
        """
        Reuse the course's client if it already knows this quiz's LTI ID;
        otherwise build a fresh session covering this quiz (plus any the
        course already knew) and replace the client. The lock stops two
        quizzes from logging in at the same time.
        """
        async with self._lock:
            client = self._clients.get(course_id)
            if client is not None and assignment_id in client._session.lti_id_by_canvas_id:
                return client

            session = await self._build_session(course_id, assignment_id, client)
            client = NewQuizClient(
                session=session,
                http=self._http,
                canvas_base_url=self._canvas_base_url,
                course_id=course_id,
                lti_id_cache=self._cache,
                session_refresher=self._refresh_session,
            )
            self._clients[course_id] = client
            return client

    async def _refresh_session(
        self, course_id: int, canvas_assignment_ids: list[int], stale_token: str
    ) -> LtiSession:
        """
        Called by a client that got a 401. Re-acquires the token ONCE for the
        whole run: if another client already refreshed while this one waited,
        its fresh token is reused instead of logging in again.
        """
        async with self._lock:
            current = self._token_session
            if current is not None and current.access_token != stale_token and not current.is_expired:
                mapping = {}
                for cid in canvas_assignment_ids:
                    lti_id = await self._cache.get(cid)
                    if lti_id is not None:
                        mapping[cid] = lti_id
                return LtiSession(
                    access_token=current.access_token,
                    lti_id_by_canvas_id=mapping,
                    acquired_at=current.acquired_at,
                    ttl_seconds=current.ttl_seconds,
                )

            logger.info("LtiParticipantProvider: token rejected (401); renewing session")
            self._token_session = None
            if self._browser is not None:
                self._browser.invalidate_token()
            session = await self._session_factory(
                canvas_base_url=self._canvas_base_url,
                course_id=course_id,
                canvas_assignment_ids=sorted(canvas_assignment_ids),
                lti_id_cache=self._cache,
            )
            self._token_session = session
            return session

    async def _build_session(
        self, course_id: int, assignment_id: int, existing: NewQuizClient | None
    ) -> LtiSession:
        """
        Make an LtiSession for a course. If the shared token is still fresh and
        every LTI ID is cached, no browser is needed; otherwise the session
        factory (the browser) runs. Raises LtiIdNotFoundError if the quiz's
        page never revealed its LTI ID.
        """
        ids = {assignment_id}
        if existing is not None:
            ids |= set(existing._session.lti_id_by_canvas_id)

        token_ok = self._token_session is not None and not self._token_session.is_expired
        all_cached = not await self._cache.missing(sorted(ids))

        if token_ok and all_cached:
            # No browser needed: shared token + cached LTI IDs.
            return LtiSession(
                access_token=self._token_session.access_token,
                lti_id_by_canvas_id={i: await self._cache.get(i) for i in ids},
                acquired_at=self._token_session.acquired_at,
                ttl_seconds=self._token_session.ttl_seconds,
            )

        logger.info(
            "LtiParticipantProvider: acquiring LTI session for course %d "
            "(assignment %d, token_ok=%s, all_cached=%s)",
            course_id, assignment_id, token_ok, all_cached,
        )
        session = await self._session_factory(
            canvas_base_url=self._canvas_base_url,
            course_id=course_id,
            canvas_assignment_ids=sorted(ids),
            lti_id_cache=self._cache,
        )
        if assignment_id not in session.lti_id_by_canvas_id:
            raise LtiIdNotFoundError(
                f"couldn't find the New Quiz LTI ID for quiz {assignment_id}: "
                "its Canvas page didn't reveal one (see the server log line "
                "'no LTI assignment ID found')"
            )
        self._token_session = session
        return session


class DemoParticipantSource:
    """
    Demo mode's stand-in for ``LtiParticipantProvider``: New Quiz
    participants come from the demo's fake Canvas, with no browser login.
    Same ``list_participants`` / ``close`` interface.
    """

    async def close(self) -> None:
        """Nothing to close."""

    async def list_participants(
        self, *, canvas_assignment_id: int, course_id: int | None = None
    ) -> list[dict]:
        """The fake New Quiz's participant records (empty for an unknown quiz)."""
        from elearning_shared import demo

        world = demo.get_fake_canvas().world
        if course_id is None or course_id not in world.courses:
            return []
        return world.content(course_id).participants.get(int(canvas_assignment_id), [])
