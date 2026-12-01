"""
Tool-local settings for gradebook_export.

Auth substitution (deliberate security improvement, not an oversight)
-----------------------------------------------------------------------
The reference tool authenticates the one non-API call this pipeline
needs (``POST /courses/:id/gradebook_csv`` — a Rails controller
endpoint, not part of the documented REST API, that only accepts
session-cookie + CSRF-token auth) by logging in through Canvas's real
login form with a plaintext ``CANVAS_USERNAME``/``CANVAS_PASSWORD`` in
its ``.env``. The reference's own README flags this as a real risk
("your `.env` file holds a real Canvas password in plaintext"), and
storing a live Canvas password server-side in a shared multi-tool
dashboard process is a meaningfully worse posture than the reference's
own single-purpose CLI tool.

This tool does NOT port ``ensure_web_session()``/login-form-scraping.
Pasted cookies stopped working once Canvas required MFA, so the session
now comes only from ``web_login.py``: the same Playwright backdoor login
(MFA solved from ``CANVAS_ADMIN_TOTP_SECRET``) the accommodations audit
already uses, with credentials already in ``.env`` for that tool.
``CANVAS_USERNAME``/``CANVAS_PASSWORD`` are dropped entirely — this class
intentionally has no property for either.

The archive password is entered in the form for each run (see
``schemas.py``), not configured here; it is never logged or echoed in
any API response.

Static process-wide ``CANVAS_ENV`` (no per-request env field), matching
``download_course_content``/``delete_inactive``.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_OUTPUT_ZIP = "gradebooks.zip"
DEFAULT_MAX_CONCURRENT_EXPORTS = 20
DEFAULT_POLL_INITIAL_WAIT = 3
DEFAULT_POLL_INTERVAL = 4
DEFAULT_POLL_MAX_WAIT = 300


class GradebookExportSettings(Settings):
    @property
    def default_term_id(self) -> int | None:
        """Term used when a run's request body doesn't override term_id. Returns None if unset (all terms)."""
        raw = os.environ.get("ENROLLMENT_TERM_ID")
        return int(raw) if raw else None

    @property
    def default_stop_on_error(self) -> bool:
        """Whether a run stops at the first failed course when the form doesn't say; STOP_ON_ERROR=1/true/yes turns it on (default off)."""
        raw = os.environ.get("STOP_ON_ERROR", "")
        return raw.strip().lower() in {"1", "true", "yes"}

    @property
    def output_zip_filename(self) -> str:
        """Filename (not path — each job writes into its own temp dir) for the output archive."""
        return os.environ.get("OUTPUT_ZIP", DEFAULT_OUTPUT_ZIP)

    @property
    def max_concurrent_exports(self) -> int:
        """How many courses export at once (thread-pool size), from MAX_CONCURRENT_EXPORTS; default 20."""
        return self._int_env("MAX_CONCURRENT_EXPORTS", DEFAULT_MAX_CONCURRENT_EXPORTS)

    @property
    def poll_initial_wait(self) -> int:
        """Seconds to wait after starting a course's export before the first progress check (POLL_INITIAL_WAIT, default 3)."""
        return self._int_env("POLL_INITIAL_WAIT", DEFAULT_POLL_INITIAL_WAIT)

    @property
    def poll_interval(self) -> int:
        """Seconds between progress checks on a course's export (POLL_INTERVAL, default 4)."""
        return self._int_env("POLL_INTERVAL", DEFAULT_POLL_INTERVAL)

    @property
    def poll_max_wait(self) -> int:
        """Seconds to keep polling one course's export before giving up on it (POLL_MAX_WAIT, default 300)."""
        return self._int_env("POLL_MAX_WAIT", DEFAULT_POLL_MAX_WAIT)

    @staticmethod
    def _int_env(key: str, default: int) -> int:
        """Read an integer env var, falling back to the default when it's unset, blank, or not a number."""
        raw = os.environ.get(key)
        if not raw or not raw.strip():
            return default
        try:
            return int(raw)
        except ValueError:
            return default


settings = GradebookExportSettings()
