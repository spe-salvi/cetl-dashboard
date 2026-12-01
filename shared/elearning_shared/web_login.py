"""
Automatic Canvas *web-session* login, shared by tools that need a browser
session instead of an API token.

Some Canvas pages have no REST API — ``POST /courses/:id/gradebook_csv``
(``gradebook_export``) and the teacher-activity page
(``teacher_activity_report``) only accept a logged-in browser session
(cookie + CSRF token). Pasting those by hand stopped being reliable once
Canvas started requiring MFA: a copied session that hasn't completed MFA
is rejected with ``403 Multi-factor authentication is required``.

This logs in the same way the accommodations audit does — Playwright, the
Canvas backdoor login, and the TOTP code solved automatically from
``CANVAS_ADMIN_TOTP_SECRET`` — then reads ``canvas_session`` and
``_csrf_token`` out of the logged-in browser. It uses the credentials
already in ``.env`` (``CANVAS_BACKDOOR_URL``, ``CANVAS_ADMIN_USERNAME``,
``CANVAS_ADMIN_PASSWORD``, optional ``CANVAS_ADMIN_TOTP_SECRET``); nothing
new is stored.

Promoted here from ``tools/gradebook_export/web_login.py`` once
``teacher_activity_report`` became its second consumer. The backdoor
login itself still lives in ``tools.accommodations_audit.session`` and is
imported lazily below; promoting that too is a pending follow-up.

Blocking (sync Playwright): call it via ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_REQUIRED_ENV = ("CANVAS_BACKDOOR_URL", "CANVAS_ADMIN_USERNAME", "CANVAS_ADMIN_PASSWORD")


def auto_login_available() -> bool:
    """
    True when the backdoor login credentials are all set in the environment.
    Tools check this before a run (and expose it to the form) so a missing
    credential fails fast instead of mid-run.
    """
    return all(os.environ.get(name) for name in _REQUIRED_ENV)


def acquire_web_session(base_url: str) -> tuple[str, str, str]:
    """
    Log in to Canvas at *base_url* in a headless browser and return
    ``(canvas_session, csrf_token, user_agent)``.

    The CSRF token is returned exactly as the cookie holds it
    (percent-encoded); the calling tool decodes it for its header. The
    browser's User-Agent must be sent along with the cookies, because
    Canvas ties the MFA-completed session to it. Raises ``LtiSessionError``
    (from the login code) if login or MFA fails, ``RuntimeError`` if the
    cookies don't appear.
    """
    # Imported lazily: Playwright and the login code are only needed if
    # this path is actually used.
    from playwright.sync_api import sync_playwright

    from tools.accommodations_audit.session import _login_via_backdoor

    base = base_url.rstrip("/")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        try:
            _login_via_backdoor(browser, context)   # closes the browser itself on failure
            page = context.new_page()
            # Canvas sets/refreshes _csrf_token on authenticated page loads.
            page.goto(f"{base}/", wait_until="load", timeout=30_000)
            user_agent = page.evaluate("navigator.userAgent")
            cookies = {c["name"]: c["value"] for c in context.cookies([base])}
        finally:
            try:
                browser.close()
            except Exception:
                pass

    session, csrf = cookies.get("canvas_session"), cookies.get("_csrf_token")
    if not session or not csrf:
        raise RuntimeError(
            "Logged in to Canvas but couldn't read the canvas_session/_csrf_token "
            f"cookies (found: {sorted(cookies)})."
        )
    logger.info("Obtained a Canvas web session by automatic login")
    return session, csrf, user_agent
