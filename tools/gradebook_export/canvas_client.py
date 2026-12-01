"""
Sync Canvas HTTP client for gradebook_export — handles two distinct auth
contexts, same as the reference tool:

  API mode  (Bearer token)
      All /api/v1/ endpoints. Standard documented REST API.

  Web mode  (session cookie + CSRF token)
      The one non-API Rails controller endpoint this pipeline needs,
      POST /courses/:id/gradebook_csv, which only accepts
      session-cookie + CSRF-token auth, not a Bearer token.

Deliberately NOT the shared async ``elearning_shared.clients.canvas_client.
CanvasClient`` — this tool's pipeline is a synchronous, ``requests`` +
``ThreadPoolExecutor`` pipeline (per the migration brief: keep it sync,
run the whole thing off the event loop via ``asyncio.to_thread``, the
same shape ``teacher_activity_report`` already established for the only
other tool in this suite with a non-API Canvas dependency), and mixing a
sync thread-pool pipeline with an async HTTP client would fight the
grain of both.

Auth substitution vs. the reference
------------------------------------
The reference's ``ensure_web_session()`` logs into Canvas's real login
form with a plaintext username/password to obtain a session cookie and
scrape a CSRF token. That whole code path is gone here — see
``config.py``'s module docstring for the full rationale. This client is
instead constructed with an already-valid ``session_cookie``/
``csrf_token`` pair (from the automatic Playwright login in
``web_login.py`` — see ``orchestration.py``) and sets them directly on the
session before the first request. There is no login step and no
``ensure_web_session``/``post_web``-triggers-login-on-first-use
behavior to preserve.

The rest of the web-session mechanics are unchanged: the same
``requests.Session`` carries both the Bearer-token API calls and the
cookie/CSRF web-controller call, and ``download_web`` still fetches the
finished CSV via the cookie session (Canvas-generated files like this
live in a user context, not the normal files API).

Historical fix preserved: a 403 from Canvas is only treated as a
rate-limit-and-retried if the response body actually says so — see
``_is_rate_limit``. A genuine permission-denied 403 raises immediately
instead of being retried 5x with backoff. (The shared async
``CanvasClient`` already makes this exact distinction for its own
callers — see its ``_is_rate_limited_403`` — but this tool's client is
a separate sync implementation, so the check is replicated here rather
than inherited.)
"""

from __future__ import annotations

import logging
import time
from typing import Any, Generator
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests
from requests import Response, Session

from tools.gradebook_export.exceptions import GradebookCanvasError

logger = logging.getLogger(__name__)


def _clean_pasted_value(value: str | None, name: str) -> str | None:
    """
    Normalise a cookie value pasted from browser dev tools.

    People copy more than the value: surrounding whitespace/quotes, a
    ``name=`` prefix, or the ``;`` that separates cookies in a Cookie header.
    """
    if value is None:
        return None
    v = value.strip().split(";", 1)[0].strip().strip('"').strip("'").strip()
    if v.lower().startswith(f"{name.lower()}="):
        v = v.split("=", 1)[1]
    return v or None


def _decode_csrf(value: str) -> str:
    """
    Canvas stores the CSRF token in the ``_csrf_token`` cookie URL-encoded
    (``AbC%2Fdef%3D%3D``), but the ``X-CSRF-Token`` header must carry the
    DECODED token (Canvas's own JavaScript does ``decodeURIComponent`` on the
    cookie before sending it). Sending the encoded form is rejected as an
    invalid authenticity token -- which Canvas reports as a bare
    ``422 {'base': 'Unexpected error, ID: unknown'}``.

    Base64 tokens never contain ``%``, so decoding only when one is present
    is safe for values that were already decoded.
    """
    return unquote(value) if "%" in value else value


class CanvasClient:
    """
    HTTP wrapper around Canvas — covers both the REST API and the one
    web-controller endpoint this tool needs.

    Parameters
    ----------
    base_url:
        Institution Canvas root, e.g. ``https://canvas.example.edu``.
    api_token:
        Canvas API access token. Used for all /api/v1/ requests.
    session_cookie / csrf_token:
        An already-valid Canvas session cookie and matching CSRF token
        (from the automatic login in ``web_login.py``). Required
        only for ``post_web``/``download_web``; if omitted, those calls
        fail with ``ValueError``.
    timeout:
        Per-request socket timeout in seconds.
    """

    _API_PREFIX = "/api/v1"

    def __init__(
        self,
        base_url: str,
        api_token: str,
        session_cookie: str | None = None,
        csrf_token: str | None = None,
        user_agent: str | None = None,
        timeout: int = 30,
    ) -> None:
        """Store connection details, seed the session cookie/CSRF token (if given), and set up the shared requests.Session used for both API and web-controller calls."""
        self._base = base_url.rstrip("/")
        self._api_token = api_token
        session_cookie = _clean_pasted_value(session_cookie, "canvas_session")
        csrf_token = _clean_pasted_value(csrf_token, "_csrf_token")
        self._csrf_token = _decode_csrf(csrf_token) if csrf_token else None
        self._timeout = timeout

        # Two sessions on purpose. ``_session`` carries the browser cookies
        # (web-controller calls + the cookie-only fallback). ``_api_session``
        # carries none, so Bearer-token API calls are authenticated by the
        # token alone: a logged-in cookie for a different user must not ride
        # along and make Canvas ask for MFA on a request the token covers.
        self._session: Session = requests.Session()
        self._api_session: Session = requests.Session()
        for _s in (self._session, self._api_session):
            _s.headers.update({
                "Accept": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
            })
        if user_agent:
            # Canvas ties an MFA-completed session to the browser that
            # logged in; under any other User-Agent the cookies are
            # refused with "Multi-factor authentication is required".
            self._session.headers["User-Agent"] = user_agent
        self._cookie_domain = urljoin(self._base, "/").split("//", 1)[-1].rstrip("/")
        if session_cookie:
            self._session.cookies.set("canvas_session", session_cookie, domain=self._cookie_domain)
            if self._csrf_token:
                # Browsers send the (encoded) _csrf_token cookie too; mirror that.
                self._session.cookies.set(
                    "_csrf_token", quote(self._csrf_token, safe=""), domain=self._cookie_domain,
                )

    @property
    def has_web_session(self) -> bool:
        """True if this client was given both a session cookie and a CSRF token."""
        # Look up by domain: a CSV download redirects to Canvas's file host
        # (*.canvas-user-content.com), which sets its own canvas_session, and
        # a name-only lookup raises CookieConflictError once both exist.
        return bool(
            self._csrf_token
            and self._session.cookies.get("canvas_session", domain=self._cookie_domain)
        )

    def verify_web_session(self) -> None:
        """
        Check that the cookie session is accepted by Canvas (no Bearer
        token, so it exercises the session itself), before starting a long
        run that would otherwise fail course by course.

        Raises ``GradebookCanvasError`` with an actionable message if not.
        """
        resp = self._session.get(
            f"{self._base}{self._API_PREFIX}/users/self",
            timeout=self._timeout,
        )
        self._raise_for_status(resp)

    # ------------------------------------------------------------------
    # Public — API (Bearer) calls
    # ------------------------------------------------------------------

    def get(self, path: str, **params: Any) -> Any:
        """GET an /api/v1/ endpoint (Bearer auth) and return the parsed JSON body."""
        return self._api_request("GET", path, params=params).json()

    def paginate(self, path: str, **params: Any) -> Generator[dict, None, None]:
        """
        Iterate all pages of a Canvas paginated endpoint, yielding one item at a time.
        Numbered pages are re-requested with the caller's own filters plus ``page=N``;
        only bookmark-style ``next`` links are followed verbatim.
        """
        params.setdefault("per_page", 100)
        base_url = self._api_url(path)
        url: str | None = base_url
        page_params: dict = params

        while url:
            resp = self._api_request("GET", url, params=page_params, absolute=True)
            data = resp.json()
            yield from (data if isinstance(data, list) else [data])
            next_url = self._next_link(resp)
            if next_url is None:
                return
            # Canvas's Link.next on later pages of /accounts/:id/courses can drop
            # filters (enrollment_term_id, state[]) and reset per_page — see
            # CONVENTIONS.md "paginate()". Reissue our own params instead.
            page = parse_qs(urlparse(next_url).query).get("page", [None])[0]
            if page is not None and not page.startswith("bookmark:"):
                url, page_params = base_url, {**params, "page": page}
            else:
                url, page_params = next_url, {}

    def download_web(self, path: str) -> bytes:
        """
        Download a file using the web session (cookie auth, no Bearer
        token). Used for Canvas-generated files such as gradebook CSVs,
        which are stored in a user context and not accessible via the
        files API. Canvas redirects to a signed S3 URL — the session
        follows it.
        """
        url = f"{self._base}/{path.lstrip('/')}"
        resp = self._session.get(
            url,
            timeout=self._timeout,
            allow_redirects=True,
            headers={"Accept": "*/*"},
        )
        self._raise_for_status(resp)
        return resp.content

    # ------------------------------------------------------------------
    # Public — Web controller (session + CSRF) calls
    # ------------------------------------------------------------------

    def post_web(self, path: str, data: dict | None = None) -> Any:
        """
        POST to a non-API Rails controller endpoint using the web
        session (cookie + CSRF token, both seeded at construction —
        there is no login step here).

        Raises
        ------
        ValueError
            If this client wasn't given a session cookie and CSRF token.
        GradebookCanvasError
            If the request itself fails.
        """
        if not self.has_web_session:
            raise ValueError(
                "A Canvas session cookie and CSRF token are required for "
                "web-controller endpoints (e.g. POST /courses/:id/gradebook_csv); "
                "they come from the automatic login."
            )

        url = f"{self._base}/{path.lstrip('/')}"
        headers = {
            "X-CSRF-Token": self._csrf_token,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
        }
        resp = self._session.post(
            url,
            data=data or {},
            headers=headers,
            timeout=self._timeout,
        )
        self._raise_for_status(resp)
        return resp.json()

    # ------------------------------------------------------------------
    # Internal — API layer
    # ------------------------------------------------------------------

    def _api_url(self, path: str) -> str:
        """Build a full API URL from a path, prefixing /api/v1 if it isn't already there. Absolute URLs (http...) are passed through unchanged."""
        if path.startswith("http"):
            return path
        if not path.startswith(self._API_PREFIX):
            path = f"{self._API_PREFIX}/{path.lstrip('/')}"
        return urljoin(self._base, path)

    def _api_request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        absolute: bool = False,
    ) -> Response:
        """
        Issue a Bearer-authenticated request to an /api/v1/ endpoint,
        retrying up to 5 times (exponential backoff) if Canvas responds
        with its rate-limit form of 403. A non-rate-limit 403 (or any
        other non-2xx) raises immediately via _raise_for_status rather
        than being retried.
        """
        url = path if absolute else self._api_url(path)
        headers = {"Authorization": f"Bearer {self._api_token}"}
        session = self._api_session

        for attempt in range(5):
            resp = session.request(
                method, url,
                params=params, json=json,
                headers=headers, timeout=self._timeout,
            )
            if resp.status_code == 403 and self._is_rate_limit(resp):
                wait = 2 ** attempt
                logger.warning("Rate-limited. Retrying in %ds…", wait)
                time.sleep(wait)
                continue
            if (
                resp.status_code == 403
                and self._is_mfa_challenge(resp)
                and session is self._api_session
                and self.has_web_session
            ):
                # The token's own user is being asked for MFA. The logged-in
                # (MFA-completed) browser session is known to work, so retry
                # this call authenticated by the cookie session alone.
                logger.warning(
                    "API token request was refused for MFA; retrying with the "
                    "logged-in browser session instead."
                )
                session, headers = self._session, {}
                continue
            self._raise_for_status(resp)
            return resp

        raise GradebookCanvasError(403, "Exceeded retry budget on rate-limit.")

    # ------------------------------------------------------------------
    # Internal — helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_mfa_challenge(resp: Response) -> bool:
        """True if a response body is Canvas asking for multi-factor authentication."""
        try:
            text = resp.text.lower()
        except Exception:
            return False
        return "multi-factor" in text or "verification required" in text

    @staticmethod
    def _is_rate_limit(resp: Response) -> bool:
        """
        Return True if a 403 response is Canvas's rate-limit response
        rather than a genuine permission error.

        Canvas overloads HTTP 403 for both cases — a real "you don't
        have access" Forbidden and "you've exceeded your API rate
        limit" both come back as status 403, distinguishable only by
        the response body, which Canvas fills with "Rate Limit
        Exceeded" specifically for throttling. Without this check,
        every permission error would be silently retried 5 times (with
        2/4/8/16/32s backoff) before finally surfacing — over a minute
        spent retrying something that was never going to succeed.
        """
        try:
            text = resp.text
        except Exception:
            return False
        return "rate limit exceeded" in text.lower()

    @staticmethod
    def _raise_for_status(resp: Response) -> None:
        """Raise GradebookCanvasError with the response's error detail (or raw text) if the response status isn't 2xx. No-op otherwise."""
        if not resp.ok:
            try:
                msg = resp.json().get("errors", resp.text)
            except Exception:
                msg = resp.text
            body = f"{msg} {resp.text or ''}".lower()
            if "multi-factor" in body or "verification required" in body:
                msg = (
                    "Canvas says this session has not completed multi-factor "
                    "authentication, so it can't be used. Log in again and copy fresh "
                    "cookies, or let the tool log in automatically (it needs "
                    "CANVAS_ADMIN_USERNAME/PASSWORD and CANVAS_ADMIN_TOTP_SECRET in .env). "
                    f"Canvas said: {msg}"
                )
            elif resp.status_code == 401:
                msg = f"The Canvas session is not logged in or has expired. Canvas said: {msg}"
            # Say WHICH request was refused: a run touches several endpoints
            # (start export, poll progress, download) and the cause differs.
            method = getattr(getattr(resp, "request", None), "method", None)
            url = getattr(resp, "url", None)
            if isinstance(method, str) and isinstance(url, str):
                msg = f"{msg} [{method} {url.split('?')[0]}]"
            raise GradebookCanvasError(resp.status_code, str(msg))

    @staticmethod
    def _next_link(resp: Response) -> str | None:
        """Extract the 'next' page URL from a Canvas Link header, or None if there isn't one."""
        for part in resp.headers.get("Link", "").split(","):
            url_part, *rels = part.strip().split(";")
            if any('rel="next"' in r for r in rels):
                return url_part.strip().strip("<>")
        return None
