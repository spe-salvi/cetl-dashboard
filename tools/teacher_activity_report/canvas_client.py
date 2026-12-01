"""
Sync Canvas REST client for teacher_activity_report.

Deliberately NOT the shared async `elearning_shared.clients.canvas_client.
CanvasClient` — this tool's pipeline is a `ThreadPoolExecutor`-based sync
pipeline (per explicit user approval: keep it sync, run the whole thing off
the event loop via `asyncio.to_thread`, rather than rewriting scraping +
API calls as async), and mixing a sync thread-pool pipeline with an async
HTTP client would fight the grain of both. Ported from the reference
tool's `app/canvas_client.py`, raising this tool's own
`TeacherActivityCanvasError`, with three fixes: 4xx errors other than 429
fail immediately instead of being retried, `search_term` is sent as an
encoded query param, and pagination follows the shared client's
page-counter strategy (see `_paginate`).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from tools.teacher_activity_report.exceptions import TeacherActivityCanvasError

logger = logging.getLogger(__name__)

MAX_RETRIES = 6
INITIAL_RETRY_DELAY = 2.0
MAX_RETRY_DELAY = 60.0
MAX_PAGES = 1000  # safety cap against an endpoint that never stops sending a next link


class CanvasClient:
    """Sync Canvas API client (requests). Handles pagination and retry with rate-limit-aware backoff, honoring Retry-After on 429s."""

    def __init__(
        self,
        base_url: str,
        token: str,
        account_id: int = 1,
        pool_size: int = 25,
    ) -> None:
        """Store connection details and set up a Bearer-authenticated requests.Session with a connection pool sized to match the caller's thread pool."""
        self._base = base_url.rstrip("/")
        self._account_id = account_id
        self._session = requests.Session()
        self._session.headers.update({"Authorization": f"Bearer {token}"})
        adapter = requests.adapters.HTTPAdapter(pool_connections=1, pool_maxsize=pool_size)
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

    # ── Public — courses ──────────────────────────────────────────────────

    def get_course_ids(self, term_id: int, search_term: str) -> list[str]:
        """Return the ids of every course in the account whose name/code matches `search_term` (in `term_id`, if given)."""
        url = f"{self._base}/api/v1/accounts/{self._account_id}/courses"
        # Passed as a param (not pasted into the URL) so characters like & + # are encoded.
        params: dict = {"search_term": search_term, "with_enrollments": True}
        if term_id:
            params["enrollment_term_id"] = term_id
        data = self._get(url, params)
        return [str(c["id"]) for c in data if c.get("id")]

    def get_course_info(self, course_id: str) -> dict:
        """Return name and SIS ID for a course."""
        url = f"{self._base}/api/v1/courses/{course_id}"
        data = self._get(url, {})
        if not isinstance(data, dict):
            return {}
        return {"course_name": data.get("name", ""), "sis_course_id": data.get("sis_course_id", "")}

    # ── Public — users ────────────────────────────────────────────────────

    def get_teacher_ids(self, course_id: str) -> list[tuple[str, str]]:
        """Return (course_id, user_id) pairs for all teachers in a course."""
        url = f"{self._base}/api/v1/courses/{course_id}/users"
        data = self._get(url, {"enrollment_role": "TeacherEnrollment"})
        return [(course_id, str(u["id"])) for u in data if u.get("id")]

    def get_user_info(self, user_id: str) -> dict:
        """Return sortable name and email for a user."""
        url = f"{self._base}/api/v1/users/{user_id}"
        data = self._get(url, {})
        if not isinstance(data, dict):
            return {}
        return {"teacher name": data.get("sortable_name", ""), "email": data.get("email", "")}

    # ── Public — submissions / comments ───────────────────────────────────

    def get_submissions_with_comments(self, course_id: str) -> list:
        """Return all student submissions for a course, with submission comments and the parent assignment name embedded in each record."""
        url = f"{self._base}/api/v1/courses/{course_id}/students/submissions"
        return self._get(url, {
            "student_ids[]": "all",
            "include[]": ["submission_comments", "assignment"],
        })

    def get_student_enrollments(self, course_id: str) -> list:
        """Return all StudentEnrollment records for a course, each carrying a 'user' sub-object."""
        url = f"{self._base}/api/v1/courses/{course_id}/enrollments"
        return self._get(url, {"type[]": "StudentEnrollment"})

    # ── Internal ──────────────────────────────────────────────────────────

    def _get(self, url: str, params: dict) -> list | dict:
        """Paginated GET with retry logic that respects Canvas's Retry-After header (accepting both a plain seconds value and an HTTP-date string)."""
        delay = INITIAL_RETRY_DELAY
        last_exc: Exception | None = None

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return self._paginate(url, params)

            except requests.HTTPError as exc:
                last_exc = exc
                status = exc.response.status_code if exc.response is not None else None

                if status == 429:
                    retry_after = exc.response.headers.get("Retry-After") if exc.response is not None else None
                    wait = delay
                    if retry_after:
                        try:
                            wait = min(float(retry_after), MAX_RETRY_DELAY)
                        except ValueError:
                            try:
                                retry_time = parsedate_to_datetime(retry_after)
                                now = datetime.now(tz=timezone.utc)
                                wait = min(max(0.0, (retry_time - now).total_seconds()), MAX_RETRY_DELAY)
                            except Exception:
                                wait = delay
                    logger.warning("Attempt %d/%d — rate limited (429). Waiting %.1fs. [%s]", attempt, MAX_RETRIES, wait, url)
                    time.sleep(wait)
                    delay = min(delay * 2, MAX_RETRY_DELAY)
                elif status is not None and 400 <= status < 500:
                    # 401/403/404 won't change on retry; failing fast saves ~1 min of backoff per call.
                    raise TeacherActivityCanvasError(f"Canvas returned {status} for {url}") from exc
                elif attempt == MAX_RETRIES:
                    raise TeacherActivityCanvasError(f"Failed after {MAX_RETRIES} attempts: {exc}") from exc
                else:
                    logger.warning("Attempt %d/%d failed: %s. Retrying in %.1fs.", attempt, MAX_RETRIES, exc, delay)
                    time.sleep(delay)
                    delay = min(delay * 2, MAX_RETRY_DELAY)

            except Exception as exc:
                last_exc = exc
                if attempt == MAX_RETRIES:
                    raise TeacherActivityCanvasError(f"Failed after {MAX_RETRIES} attempts: {exc}") from exc
                logger.warning("Attempt %d/%d failed: %s. Retrying in %.1fs.", attempt, MAX_RETRIES, exc, delay)
                time.sleep(delay)
                delay = min(delay * 2, MAX_RETRY_DELAY)

        raise TeacherActivityCanvasError(f"Failed after {MAX_RETRIES} attempts: {last_exc}")

    def _paginate(self, url: str, params: dict) -> list | dict:
        """Collect every page of a list endpoint (or return the single object a non-list endpoint sends).

        Mirrors the shared async client's strategy: for ordinary `page=N`
        pagination it reissues the original params with its own page counter,
        because `/accounts/:id/courses` has been seen sending a Link.next that
        drops the term/search filters. Only bookmark-style next links
        (`page=bookmark:...`) are followed verbatim, since those endpoints
        reject a manual page number.
        """
        results: list = []
        base_params = {**params, "per_page": 100}
        page = 1
        next_url: str | None = None

        for _ in range(MAX_PAGES):
            if next_url:
                resp = self._session.get(next_url, params=None, timeout=30)
            else:
                resp = self._session.get(url, params={**base_params, "page": page}, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return data
            if isinstance(data, list):
                results.extend(data)

            raw_next = resp.links.get("next", {}).get("url")
            if not raw_next:
                return results
            if next_url or "bookmark" in raw_next.lower():
                next_url = raw_next
            else:
                page += 1

        logger.warning("Pagination hit the safety cap of %d pages for %s; data may be truncated.", MAX_PAGES, url)
        return results
