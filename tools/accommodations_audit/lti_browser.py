"""
One long-lived browser for an audit run's New Quiz LTI lookups.

``session.acquire_lti_session`` launches a browser, logs in (with MFA),
visits the pages it needs and closes the browser again. That is fine for
a single course, but an audit can touch dozens of courses, and every call
repeated the whole launch + login + MFA sequence.

``LtiBrowser`` logs in ONCE and keeps the browser context -- cookies, SSO
and LTI sessions included -- alive, so each later quiz costs one page
navigation. It is used as the provider's session factory (same call
signature as ``acquire_lti_session``) and must be ``close()``d at the end
of the run.

Threading: Playwright's sync API objects are tied to the thread that
created them, so every browser operation runs on this object's own
single-thread executor. That also keeps it independent of the asyncio
event loop policy (see session.py's "Sync API, run in a worker thread").
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from playwright.sync_api import sync_playwright

from elearning_shared.exceptions import LtiSessionError
from tools.accommodations_audit.lti_id_cache import LtiIdCache
from tools.accommodations_audit.session import (
    LtiSession,
    _extract_from_assignment_page,
    _login_via_backdoor,
)

logger = logging.getLogger(__name__)


class LtiBrowser:
    """Logged-in browser kept open across many quiz lookups."""

    # Retry policy for a lookup that comes back without what it needed
    # (transient navigation/launch failure, or a dead Canvas login session).
    MAX_ATTEMPTS = 3
    RETRY_BASE_DELAY = 2.0   # seconds; doubles each attempt (2s, 4s)

    def __init__(self) -> None:
        """Set up the single worker thread; the browser itself isn't launched until first needed."""
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lti-browser")
        self._playwright = None
        self._browser = None
        self._context = None
        self._token: str | None = None
        self._closed = False
        self._fatal: LtiSessionError | None = None   # token could not be obtained this run

    # -- public (async) ------------------------------------------------

    async def acquire_session(
        self,
        *,
        canvas_base_url: str,
        course_id: int,
        canvas_assignment_ids: list[int],
        lti_id_cache: LtiIdCache,
    ) -> LtiSession:
        """
        Same contract as ``session.acquire_lti_session``: return an
        ``LtiSession`` with a Bearer token and an LTI ID for every
        requested assignment. Cached IDs are not re-discovered, and the
        browser is only touched for what is missing.
        """
        if self._fatal is not None:
            # Already failed to get a token after all retries this run; don't
            # repeat the whole login cycle for each of the remaining quizzes.
            raise self._fatal

        loop = asyncio.get_running_loop()
        last_error: Exception | None = None

        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            uncached = await lti_id_cache.missing(canvas_assignment_ids)
            # Visit every uncached quiz for its LTI ID; if all are cached but
            # we have no token, one cached quiz's page yields it.
            to_visit = list(uncached)
            if not to_visit and self._token is None:
                to_visit = [canvas_assignment_ids[0]]
            if not to_visit:
                break   # everything cached and a token in hand: no browser needed

            try:
                discovered, token = await loop.run_in_executor(
                    self._executor, self._visit_sync,
                    canvas_base_url, course_id, to_visit,
                )
            except LtiSessionError as exc:   # login failed
                discovered, token, last_error = {}, None, exc

            if discovered:
                await lti_id_cache.set_many(discovered)
            if token:
                self._token = token

            still_missing = await lti_id_cache.missing(canvas_assignment_ids)
            if self._token is not None and not still_missing:
                break
            if attempt == self.MAX_ATTEMPTS:
                break

            delay = self.RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.warning(
                "LTI browser: attempt %d/%d incomplete (token=%s, %d quiz ID(s) "
                "missing); retrying in %.0fs",
                attempt, self.MAX_ATTEMPTS, self._token is not None,
                len(still_missing), delay,
            )
            if self._token is None:
                # No token at all: a stale/dead Canvas login is the usual cause,
                # so start from a fresh login.
                await loop.run_in_executor(self._executor, self._close_sync)
            # (If we do have a token the login is fine and just this quiz's
            # page didn't reveal its ID: retry the visit, don't re-login.)
            await asyncio.sleep(delay)

        if self._token is None:
            await loop.run_in_executor(self._executor, self._close_sync)
            if last_error is not None:
                self._fatal = last_error if isinstance(last_error, LtiSessionError) else LtiSessionError(str(last_error))
                raise self._fatal
            self._fatal = LtiSessionError(
                "Logged in, but no access token was extracted from the New Quiz "
                "LTI launch after %d attempts. Check the log for the 'no access "
                "token' diagnostics (final page URL and the LTI responses seen)."
                % self.MAX_ATTEMPTS
            )
            raise self._fatal

        mapping = {}
        for cid in canvas_assignment_ids:
            lti_id = await lti_id_cache.get(cid)
            if lti_id is not None:
                mapping[cid] = lti_id
        return LtiSession(access_token=self._token, lti_id_by_canvas_id=mapping)

    def invalidate_token(self) -> None:
        """Forget the token (e.g. after a 401) so the next acquire fetches a new one."""
        self._token = None

    async def close(self) -> None:
        """Shut the browser and its worker thread down. Called once at the end of an audit run; safe to call twice."""
        if self._closed:
            return
        self._closed = True
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(self._executor, self._close_sync)
        finally:
            self._executor.shutdown(wait=False)

    # -- worker-thread side -------------------------------------------

    def _ensure_open_sync(self) -> None:
        """Launch headless Chromium and log in to Canvas the first time a page visit needs it (worker thread only)."""
        if self._context is not None:
            return
        logger.info("LTI browser: launching and logging in (once per audit run)")
        self._playwright = sync_playwright().start()
        try:
            self._browser = self._playwright.chromium.launch(headless=True)
            self._context = self._browser.new_context()
            _login_via_backdoor(self._browser, self._context)
        except Exception:
            self._close_sync()
            raise

    def _visit_sync(
        self, canvas_base_url: str, course_id: int, assignment_ids: list[int],
    ) -> tuple[dict[int, int], str | None]:
        """
        Open each quiz's Canvas page in turn and collect its LTI ID plus the
        first Bearer token seen. Runs on the worker thread; a page that fails
        is logged and skipped.
        """
        self._ensure_open_sync()
        discovered: dict[int, int] = {}
        token: str | None = None
        for cid in assignment_ids:
            try:
                lti_id, tok = _extract_from_assignment_page(
                    context=self._context,
                    canvas_base_url=canvas_base_url,
                    course_id=course_id,
                    canvas_assignment_id=cid,
                    token_only=False,
                )
            except Exception as exc:
                logger.warning("LTI browser: failed on assignment %d: %s", cid, exc)
                continue
            if tok and token is None:
                token = tok
            if lti_id is not None:
                discovered[cid] = lti_id
                logger.info("LTI browser: canvas_assignment_id %d → lti_id %d", cid, lti_id)
        return discovered, token

    def _close_sync(self) -> None:
        """Close the browser context, browser and Playwright driver, ignoring errors (worker thread only)."""
        for obj in (self._context, self._browser):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass
        try:
            if self._playwright is not None:
                self._playwright.stop()
        except Exception:
            pass
        self._context = self._browser = self._playwright = None
