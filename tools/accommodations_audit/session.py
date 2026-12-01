"""
LTI session management for the New Quiz service.

The New Quiz service (example.quiz-lti-pdx-prod.instructure.com) uses a
short-lived Bearer token that is issued during the LTI launch handshake. This
token cannot be obtained from the Canvas API — it must be extracted from the
HTML response of the LTI launch POST, which is only triggered when a browser
navigates to a Canvas assignment page that uses the New Quiz external tool.

Auth flow
---------
1. Playwright opens a browser window and navigates to Canvas login.
2. The user logs in via the Canvas backdoor (username/password). If the
   account has authenticator-app MFA enabled, Canvas then presents a
   6-digit TOTP challenge, which is solved automatically from
   CANVAS_ADMIN_TOTP_SECRET (see ``_complete_mfa_if_challenged``).
3. Playwright navigates to a Canvas assignment page for each uncached quiz.
   - Canvas embeds an iframe that POSTs the LTI launch to the LTI service.
   - Playwright intercepts the LTI launch response and extracts:
       a. access_token  — the Bearer token (account-scoped, reusable)
       b. launch_url    — contains the LTI assignment ID
4. The browser context is kept open across all navigations so the LTI
   session cookie persists without re-authentication.
5. The browser closes after all uncached IDs are discovered.

Sync API, run in a worker thread
---------------------------------
This uses Playwright's *sync* API (``playwright.sync_api``), driven from
``acquire_lti_session`` (an async function) via ``asyncio.to_thread``,
not the async API directly. That's deliberate, not a stylistic choice:
Playwright's async API launches its browser as a subprocess through
asyncio's subprocess machinery, which requires the Proactor event loop
on Windows — and when this runs under uvicorn's CLI, our application
code is imported *after* uvicorn has already created its event loop
with whatever policy was active at that point, so there's no reliable
place left to set that policy from inside this codebase. The sync API
sidesteps the whole problem: it manages its driver subprocess itself,
outside asyncio entirely, so it doesn't care what event loop (if any)
the calling thread has. ``asyncio.to_thread`` just keeps it from
blocking the main event loop while it runs.

One real consequence: assignment-page navigation, which used to run
concurrently across tabs via ``asyncio.gather``, is now sequential —
the sync API has no equivalent to awaiting several pages at once. LTI
ID discovery for a course with many quizzes takes longer than it used
to as a result. Acceptable for a login step that happens once per
course per audit run; worth revisiting (e.g. one thread per tab) if it
becomes a real bottleneck for large courses.

Token lifetime
--------------
The token appears to be session-scoped with no explicit expiry in the payload.
We conservatively treat it as valid for 2 hours. If a 401 is received during
an API call, the caller should re-acquire the session via acquire_lti_session().

LTI ID mapping
--------------
Canvas assignment IDs (e.g. 189437) differ from LTI service assignment IDs
(e.g. 10199). The mapping is discovered via the launch_url in launch_params
and persisted by LtiIdCache so Playwright only runs for new quizzes.

Exceptions raised
-----------------
LtiSessionError    Playwright login failed, an MFA challenge appeared with
                    no TOTP secret configured, or the token could not be
                    extracted.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pyotp
from playwright.sync_api import sync_playwright, Response, TimeoutError as PlaywrightTimeoutError

from tools.accommodations_audit.lti_id_cache import LtiIdCache
from elearning_shared.config import settings
from elearning_shared.exceptions import LtiSessionError

logger = logging.getLogger(__name__)

# Regex to extract the LTI assignment ID from the launch_url.
# launch_url looks like:
#   https://example.quiz-lti-pdx-prod.instructure.com/build/10199?
_LAUNCH_URL_RE = re.compile(r'/build/(\d+)')

# The New Quiz service also exposes the LTI assignment ID in the API paths the
# page calls once launched (".../api/assignments/13109/...") and in the final
# page URL (".../assignments/<canvas id>/build/13109"). These keep working when
# the launch response itself changes shape.
_API_ASSIGNMENT_RE = re.compile(r'/api/assignments/(\d+)')

# Any quiz-service URL that embeds the LTI assignment ID. Only ever applied to
# URLs on the quiz-service host: on the Canvas host the same numbers are
# Canvas assignment IDs, which are NOT what the participants API wants.
_LTI_HOST_ID_RE = re.compile(r'/(?:build|moderate|api/assignments|assignments)/(\d+)')

# Regex to extract the access_token from the raw HTML response body.
# We use regex rather than JSON parsing because the token is embedded
# in a JavaScript variable inside the HTML page.
_ACCESS_TOKEN_RE = re.compile(r'"access_token"\s*:\s*"([^"]+)"')

# Conservative token TTL. The LTI service does not expose expiry in the token.
_TOKEN_TTL_SECONDS = 7200

# Candidate selectors for Canvas's TOTP verification field. Canvas's
# open-source OTP controller (login/otp) names the field
# "otp_login[verification_code]"; the rest are generic fallbacks in case
# a Canvas upgrade or theme customization changes the markup. If MFA
# automation ever stops finding the field, run once with
# `p.chromium.launch(headless=False)` in `_run_playwright`, watch the
# real page, and add its actual selector to the front of this list.
_OTP_INPUT_SELECTORS = [
    'input[name="otp_login[verification_code]"]',
    'input[autocomplete="one-time-code"]',
    'input[name*="verification_code"]',
    'input[name*="otp"]',
]

# How long to wait for an MFA challenge to appear before assuming the
# account has no MFA (or the password step already failed outright).
_OTP_DETECT_TIMEOUT_MS = 8_000

@dataclass
class LtiSession:
    """
    Holds the Bearer token and LTI ID mappings acquired during a Playwright
    session. Shared across all API calls for the duration of an audit run.

    Attributes
    ----------
    access_token:
        Bearer token for the LTI service API.
    lti_id_by_canvas_id:
        Maps Canvas assignment IDs to LTI service assignment IDs.
    acquired_at:
        UTC timestamp when the session was created.
    ttl_seconds:
        Conservative token lifetime. The LTI service does not expose
        expiry; 2 hours is a safe default.
    """

    access_token: str
    lti_id_by_canvas_id: dict[int, int]
    acquired_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ttl_seconds: int = _TOKEN_TTL_SECONDS

    @property
    def is_expired(self) -> bool:
        """True if the token has likely expired based on its TTL."""
        age = datetime.now(timezone.utc) - self.acquired_at
        return age > timedelta(seconds=self.ttl_seconds)

    @property
    def auth_header(self) -> str:
        """Authorization header value for LTI service API requests."""
        return f"Bearer {self.access_token}"

async def acquire_lti_session(
    *,
    canvas_base_url: str,
    course_id: int,
    canvas_assignment_ids: list[int],
    lti_id_cache: LtiIdCache,
) -> LtiSession:
    """
    Launch a visible browser, log in to Canvas, then discover LTI IDs
    for all uncached assignments and extract the Bearer token.

    Parameters
    ----------
    canvas_base_url:
        Base URL of the Canvas instance.
    course_id:
        Canvas course ID used to construct assignment URLs.
    canvas_assignment_ids:
        All Canvas assignment IDs that need participants data in this run.
    lti_id_cache:
        Persistent cache. Already-cached IDs are skipped; newly discovered
        IDs are written back to the cache before returning.

    Returns
    -------
    LtiSession with the Bearer token and a complete lti_id_by_canvas_id
    mapping for all requested assignment IDs (cached + newly discovered).

    Raises
    ------
    LtiSessionError
        If Playwright fails to log in or cannot extract an access token.
    """
    # Build the complete mapping from cache first.
    lti_id_by_canvas_id: dict[int, int] = {}
    for cid in canvas_assignment_ids:
        cached = await lti_id_cache.get(cid)
        if cached is not None:
            lti_id_by_canvas_id[cid] = cached

    uncached = await lti_id_cache.missing(canvas_assignment_ids)

    access_token: str | None = None

    if uncached:
        logger.info(
            "LTI session: %d assignment(s) not in cache, launching browser",
            len(uncached),
        )
        discovered, access_token = await asyncio.to_thread(
            _run_playwright_sync,
            canvas_base_url=canvas_base_url,
            course_id=course_id,
            canvas_assignment_ids=uncached,
        )
        lti_id_by_canvas_id.update(discovered)
        await lti_id_cache.set_many(discovered)
    else:
        logger.info(
            "LTI session: all %d assignment(s) found in cache",
            len(canvas_assignment_ids),
        )

    if access_token is None:
        # All IDs were cached but we still need a fresh token.
        # Load any one assignment page to get the token.
        logger.info("LTI session: acquiring token from first cached assignment")
        _, access_token = await asyncio.to_thread(
            _run_playwright_sync,
            canvas_base_url=canvas_base_url,
            course_id=course_id,
            canvas_assignment_ids=[canvas_assignment_ids[0]],
            token_only=True,
        )

    if access_token is None:
        raise LtiSessionError(
            "Playwright completed but no access token was extracted. "
            "The LTI launch may not have fired — check that the assignment "
            "is a New Quiz and that the browser reached the assignment page."
        )

    return LtiSession(
        access_token=access_token,
        lti_id_by_canvas_id=lti_id_by_canvas_id,
    )

def _complete_mfa_if_challenged(login_page) -> None:
    """
    Solve Canvas's TOTP challenge if one appears after the password step.

    Waits up to ``_OTP_DETECT_TIMEOUT_MS`` for any of
    ``_OTP_INPUT_SELECTORS`` to appear. If none appear, this is a no-op —
    the account either has no MFA enrolled, or the password step already
    failed outright (in which case the subsequent ``wait_for_url`` call
    is what surfaces the failure).

    The original async version raced each selector as a separate task
    (``asyncio.wait(..., return_when=FIRST_COMPLETED)``); the sync API has
    no per-selector task to race. A single CSS selector list
    (comma-joined) does the same job in one call — Playwright resolves it
    against the first matching element among all of them — so detection
    is still bounded by one timeout window total, not one per selector.

    Parameters
    ----------
    login_page:
        The Playwright page currently on (or just past) the Canvas
        backdoor login form.

    Raises
    ------
    LtiSessionError
        If an MFA challenge appears but CANVAS_ADMIN_TOTP_SECRET isn't
        configured.
    """
    combined_selector = ", ".join(_OTP_INPUT_SELECTORS)

    try:
        otp_input = login_page.wait_for_selector(
            combined_selector, timeout=_OTP_DETECT_TIMEOUT_MS,
        )
    except PlaywrightTimeoutError:
        # No challenge within the window — nothing to do here.
        return

    if otp_input is None:
        return

    logger.info("LTI session: MFA challenge detected")

    secret = settings.canvas_admin_totp_secret
    if not secret:
        raise LtiSessionError(
            "Canvas is asking for an MFA code but CANVAS_ADMIN_TOTP_SECRET "
            "is not set. Add the authenticator app's base32 secret for the "
            "backdoor admin account to your .env as CANVAS_ADMIN_TOTP_SECRET."
        )

    code = pyotp.TOTP(secret).now()
    otp_input.fill(code)
    otp_input.press("Enter")
    logger.info("LTI session: MFA code submitted")

    # Don't carry on (and close the page) while the code is still being
    # verified: a login whose MFA step never finished is a session Canvas
    # keeps asking to "complete multi-factor authentication".
    try:
        login_page.wait_for_selector(combined_selector, state="hidden", timeout=20_000)
        login_page.wait_for_load_state("networkidle", timeout=20_000)
        logger.info("LTI session: MFA code accepted")
    except PlaywrightTimeoutError:
        logger.warning(
            "LTI session: the MFA form was still showing 20s after the code was "
            "submitted; the code may have been rejected (clock drift on "
            "CANVAS_ADMIN_TOTP_SECRET?)"
        )

def _wait_for_canvas_session(context, timeout_seconds: float = 45.0) -> None:
    """
    Block until Canvas accepts this browser context's cookies.

    Polls ``/api/v1/users/self`` (200 once logged in, 401 before). Raises
    ``LtiSessionError`` if the session never materialises, so a login that
    silently didn't complete fails here -- not later as "no access token"
    after the assignment page bounces to the SSO page.
    """
    deadline = time.monotonic() + timeout_seconds
    last: object = None
    while time.monotonic() < deadline:
        try:
            resp = context.request.get(f"{settings.canvas_base_url}/api/v1/users/self")
            last = resp.status
            if resp.status == 200:
                return
        except Exception as exc:  # network blip while redirects settle
            last = str(exc)
        time.sleep(1.5)
    raise LtiSessionError(
        "Canvas login did not produce a session "
        f"(last /api/v1/users/self result: {last}). The SSO step may not have "
        "completed, or the account was challenged again."
    )


def _close_quietly(browser) -> None:
    """
    Close *browser*, ignoring errors.

    Used on the failure path: if the Playwright driver has already died
    (e.g. the server was restarted mid-login), ``browser.close()`` raises
    its own "Connection closed" error, which would otherwise replace the
    real failure being reported.
    """
    try:
        browser.close()
    except Exception as exc:
        logger.debug("LTI session: browser.close() failed during cleanup: %s", exc)


def _login_via_backdoor(browser, context) -> None:
    """
    Log in to Canvas through the backdoor URL (+ MFA if challenged) in *context*.

    Closes *browser* and raises ``LtiSessionError`` if login fails. Shared by
    the one-shot ``_run_playwright_sync`` and the long-lived ``LtiBrowser``.
    """
    # Login is fully automated via env vars — no interactive steps needed.
    login_page = context.new_page()
    logger.info(
        "LTI session: logging in via backdoor as %s",
        settings.canvas_admin_username,
    )

    login_page.goto(settings.canvas_backdoor_url)
    # This institution's "Canvas backdoor" URL routes through the
    # institution's SSO identity-provider widget (branded to look
    # like Canvas's own login page, but not Canvas's native
    # pseudonym_session[...] form) — confirmed by inspecting the
    # rendered page: no `name` attribute on the inputs at all, and
    # the submit control is a <button>, not <input type="submit">.
    # data-testid is the stable hook here.
    login_page.fill(
        'input[data-testid="username-input"]',
        settings.canvas_admin_username,
    )
    login_page.fill(
        'input[data-testid="password-input"]',
        settings.canvas_admin_password,
    )
    login_page.click('button[data-testid="login-button"]')

    try:
        # Canvas serves the MFA challenge (if any) under the same
        # base URL as a normal logged-in page, so waiting on
        # wait_for_url alone can't tell "landed on MFA page" apart
        # from "actually logged in" — resolve any challenge first.
        _complete_mfa_if_challenged(login_page)
        login_page.wait_for_url(
            f"{settings.canvas_base_url}/**",
            timeout=30_000,
            wait_until="networkidle",
        )
        # wait_for_url is not proof of login: the backdoor login page is itself
        # under the Canvas domain, and the SSO round-trip may still be in
        # flight. Ask Canvas directly whether this context has a session.
        _wait_for_canvas_session(context)
    except LtiSessionError:
        _close_quietly(browser)
        raise
    except Exception as exc:
        _close_quietly(browser)
        raise LtiSessionError(
            f"Canvas backdoor login failed or timed out: {exc}"
        ) from exc

    logger.info("LTI session: login successful")
    login_page.close()


def _run_playwright_sync(
    *,
    canvas_base_url: str,
    course_id: int,
    canvas_assignment_ids: list[int],
    token_only: bool = False,
) -> tuple[dict[int, int], str | None]:
    """
    Open a browser, log in via the Canvas backdoor, then navigate to each
    assignment page in turn to intercept LTI launch responses.

    Sync Playwright, run via ``asyncio.to_thread`` from
    ``acquire_lti_session`` — see the module docstring's "Sync API, run
    in a worker thread" section for why. Navigation across assignment
    pages is sequential here (the async version's ``asyncio.gather``
    across tabs has no sync equivalent); each page still gets its own
    response listener, same as before, just one at a time.

    Returns (lti_id_by_canvas_id, access_token).

    Raises
    ------
    LtiSessionError
        If the Canvas backdoor login fails or times out.
    """
    discovered: dict[int, int] = {}
    access_token: str | None = None

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        _login_via_backdoor(browser, context)

        # --- Step 2: Navigate to assignment pages, one at a time ---
        for cid in canvas_assignment_ids:
            try:
                lti_id, token = _extract_from_assignment_page(
                    context=context,
                    canvas_base_url=canvas_base_url,
                    course_id=course_id,
                    canvas_assignment_id=cid,
                    token_only=token_only,
                )
            except Exception as exc:
                logger.warning(
                    "LTI session: failed to extract from assignment %d: %s",
                    cid, exc,
                )
                continue

            if token is not None and access_token is None:
                access_token = token
                logger.info("LTI session: access token acquired")

            if lti_id is not None and not token_only:
                discovered[cid] = lti_id
                logger.info(
                    "LTI session: canvas_assignment_id %d → lti_id %d",
                    cid, lti_id,
                )

        browser.close()

    return discovered, access_token

def _extract_from_assignment_page(
    *,
    context,
    canvas_base_url: str,
    course_id: int,
    canvas_assignment_id: int,
    token_only: bool,
) -> tuple[int | None, str | None]:
    """
    Open a new tab, navigate to the Canvas assignment page, and intercept
    the LTI launch response to extract the LTI assignment ID and token.

    Returns (lti_id, access_token). Either may be None if not found.
    """
    lti_id: int | None = None
    token: str | None = None
    lti_responses: list[str] = []   # diagnostics: every LTI-service response seen
    lti_requests: list[str] = []    # diagnostics: every LTI-service request path seen

    page = context.new_page()

    def handle_response(response: Response) -> None:
        """
        Playwright network-response callback: watch for the LTI launch
        response, and if this is it, pull the access token (always) and
        the LTI assignment ID (unless `token_only`) out of its body via
        regex, storing them in the enclosing `lti_id`/`token` variables.
        """
        nonlocal lti_id, token
        if "quiz-lti-pdx-prod" not in response.url:
            return
        lti_responses.append(f"{response.status} {response.url.split('?')[0]}")
        if "/launch" not in response.url:   # "/lti/launch" (old) or "/api/native/launch"
            return
        if response.status != 200:
            return

        try:
            body = response.text()
        except Exception as exc:
            logger.warning(
                "LTI session: could not read launch response body: %s", exc
            )
            return

        token_match = _ACCESS_TOKEN_RE.search(body)
        if token_match:
            token = token_match.group(1)

        if not token_only:
            launch_url_match = re.search(r'"launch_url"\s*:\s*"([^"]+)"', body)
            if launch_url_match:
                lti_id_match = _LAUNCH_URL_RE.search(launch_url_match.group(1))
                if lti_id_match:
                    lti_id = int(lti_id_match.group(1))

    def handle_request(request) -> None:
        """
        Watch requests to the quiz service. Once launched, the page calls its
        API with ``Authorization: Bearer <token>`` and paths containing the
        LTI assignment ID -- both are reliable even if the launch response
        format changes.
        """
        nonlocal lti_id, token
        if "quiz-lti-pdx-prod" not in request.url:
            return
        if token is None:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer ") and len(auth) > 10:
                token = auth[7:].strip()
        lti_requests.append(request.url.split("?")[0].split(".com", 1)[-1])
        if lti_id is None and not token_only:
            m = _LTI_HOST_ID_RE.search(request.url)
            if m:
                lti_id = int(m.group(1))

    page.on("response", handle_response)
    page.on("request", handle_request)

    url = (
        f"{canvas_base_url}/courses/{course_id}"
        f"/assignments/{canvas_assignment_id}"
        f"?display=full_width_with_nav"
    )
    logger.debug("LTI session: navigating to %s", url)

    try:
        page.goto(url, timeout=30_000, wait_until="networkidle")
    except Exception as exc:
        logger.warning(
            "LTI session: navigation to assignment %d timed out or failed: %s",
            canvas_assignment_id,
            exc,
        )
    finally:
        final_url = page.url
        page.remove_listener("response", handle_response)
        page.remove_listener("request", handle_request)
        page.close()

    if lti_id is None and not token_only:
        m = _LAUNCH_URL_RE.search(final_url)   # ".../assignments/<id>/build/<lti id>"
        if m:
            lti_id = int(m.group(1))

    if lti_id is None and not token_only:
        logger.warning(
            "LTI session: no LTI assignment ID found for assignment %d. Final page "
            "URL: %s. LTI-service requests seen (%d): %s",
            canvas_assignment_id, final_url, len(lti_requests),
            "; ".join(lti_requests[:15]) or "none",
        )

    if token is None:
        logger.warning(
            "LTI session: no access token from assignment %d. Final page URL: %s. "
            "LTI-service responses seen (%d): %s",
            canvas_assignment_id, final_url, len(lti_responses),
            "; ".join(lti_responses[:10]) or "none",
        )

    return lti_id, token
