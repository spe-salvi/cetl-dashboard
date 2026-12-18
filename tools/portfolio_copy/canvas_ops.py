"""
Canvas operations for portfolio_copy, built on the shared
``elearning_shared.clients.canvas_client.CanvasClient`` (httpx-based)
rather than the reference's own standalone aiohttp ``CanvasClient``.

Covers both source modes this tool supports: listing every course in
a sub-account (get_courses, for Faculty Awards) and searching by
username (find_portfolio_by_username, for Tenure & Promotion), plus
the shared create_course/copy_course/_poll_migration steps both modes
converge on.

``_poll_migration``'s polling loop still uses ``asyncio.sleep`` between
``canvas.get_json(progress_url)`` calls exactly as the reference did —
this is the "wait for actual completion, not just queued" fix
documented in the reference README's "Notes from the documentation
pass", and it is preserved unchanged here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.portfolio_copy.exceptions import CourseCopyError, PortfolioNotFoundError
from tools.portfolio_copy.models import Course

logger = logging.getLogger(__name__)

# Canvas defaults to 10 items per page; ask for its maximum to cut round trips.
_PER_PAGE = 100


def _course_from_row(row: dict) -> Course:
    """Turn one Canvas course JSON object into a Course. Canvas can send a null name or course_code, so both fall back to ""."""
    return Course(
        id=row["id"],
        name=row.get("name") or "",
        course_code=row.get("course_code") or "",
    )


async def get_courses(canvas: CanvasClient, account_id: int) -> list[Course]:
    """Return all courses in a Canvas sub-account. Used by sub-account-mode profiles (e.g. Faculty Awards)."""
    logger.debug("Fetching courses for account %d", account_id)
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"per_page": _PER_PAGE},
    )
    courses: list[Course] = []
    for row in rows:
        try:
            courses.append(_course_from_row(row))
        except KeyError as exc:
            logger.warning("Skipping malformed course record: %s", exc)
    logger.debug("Found %d courses in account %d", len(courses), account_id)
    return courses


async def account_exists(canvas: CanvasClient, account_id: int) -> bool:
    """
    True if the account/sub-account exists on this Canvas
    (``GET /api/v1/accounts/:id``), False on a 404. Any other error
    (permissions, server errors) is raised as-is.
    """
    try:
        await canvas.request_json("GET", f"/api/v1/accounts/{account_id}")
    except CanvasApiError as exc:
        if exc.status_code == 404:
            return False
        raise
    return True


async def get_courses_directly_in(canvas: CanvasClient, account_id: int) -> list[Course]:
    """
    Return the courses that sit directly in a sub-account. Canvas's account
    course list also returns courses from the account's child sub-accounts,
    so rows whose account_id is not `account_id` (or is missing) are dropped.
    Used by overwrite runs to find the old copies they may delete, so
    nothing outside the target sub-account is ever a candidate.
    """
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"per_page": _PER_PAGE},
    )
    courses: list[Course] = []
    for row in rows:
        if row.get("account_id") != account_id:
            continue
        try:
            courses.append(_course_from_row(row))
        except KeyError as exc:
            logger.warning("Skipping malformed course record: %s", exc)
    return courses


async def delete_course(canvas: CanvasClient, course_id: int) -> None:
    """
    WRITES to Canvas: deletes a course (``DELETE /courses/:id?event=delete``).
    This is Canvas's normal delete: an admin can still restore the course
    from the account's "Restore deleted courses" page. Raises
    CourseCopyError if Canvas does not confirm the delete.
    """
    logger.debug("Deleting course %d", course_id)
    result = await canvas.request_json(
        "DELETE", f"/api/v1/courses/{course_id}", params={"event": "delete"},
    )
    if not (result or {}).get("delete"):
        raise CourseCopyError(f"Canvas did not confirm deleting course {course_id}")


async def find_portfolio_by_username(
    canvas: CanvasClient, username: str, root_account_id: int
) -> Course:
    """
    Search the root account for a course matching the given username.
    Used by search-mode profiles (e.g. Tenure & Promotion).

    If more than one course comes back, prefers one whose course code
    exactly matches "P-{username}" (case-insensitive) and otherwise
    falls back to the first search result — this exact-match heuristic
    is preserved as-is from the reference's more advanced original
    implementation (see the reference README: it may rarely or never
    actually fire given real username conventions, that's expected and
    not something to "fix" here).

    Raises PortfolioNotFoundError if no courses are returned.
    """
    logger.debug("Searching for portfolio: username=%s", username)
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{root_account_id}/courses",
        params={"search_term": username, "per_page": _PER_PAGE},
    )
    if not rows:
        raise PortfolioNotFoundError(
            f"No portfolio found for username '{username}'. "
            "Check that the email is correct and the faculty member has a Canvas portfolio."
        )
    expected_prefix = f"P-{username}".lower()
    row = next(
        (r for r in rows if (r.get("course_code") or "").lower() == expected_prefix),
        rows[0],
    )
    return _course_from_row(row)


async def create_course(canvas: CanvasClient, sub_account_id: int, name: str, course_code: str) -> int:
    """WRITES to Canvas: creates a new, empty course in the given sub-account and returns its ID. First write step of each copy."""
    logger.debug("Creating course '%s' in account %d", course_code, sub_account_id)
    data = {
        "course[name]": name,
        "course[course_code]": course_code,
    }
    result = await canvas.request_json(
        "POST", f"/api/v1/accounts/{sub_account_id}/courses", data=data,
    )
    course_id = (result or {}).get("id")
    if not course_id:
        raise CourseCopyError(f"Canvas did not return an ID for new course '{course_code}'")
    logger.debug("Created course %d (%s)", course_id, course_code)
    return course_id


async def copy_course(
    canvas: CanvasClient,
    dest_course_id: int,
    source_course_id: int,
    poll_interval: float = 2.0,
    timeout_seconds: float = 900.0,
    on_wait: Callable[[str | None, float], None] | None = None,
) -> None:
    """
    Copy source_course_id's content into dest_course_id via a Canvas
    content migration, and wait for it to actually finish.

    on_wait(state, seconds_waited), if given, is called on each check
    while the copy is still running, so the caller can show progress.

    Content migrations are asynchronous on Canvas's side — the POST
    that starts one returns as soon as it's queued, not once the copy
    is done. This polls the returned progress_url until Canvas reports
    the migration as "completed".

    Raises:
        CourseCopyError: If Canvas reports the migration as "failed",
            or if it hasn't finished within timeout_seconds (guards
            against a stuck migration silently being reported as a
            success).
    """
    logger.debug("Copying course %d -> %d", source_course_id, dest_course_id)
    data = {
        "migration_type": "course_copy_importer",
        "settings[source_course_id]": source_course_id,
    }
    result = await canvas.request_json(
        "POST", f"/api/v1/courses/{dest_course_id}/content_migrations", data=data,
    )

    progress_url = (result or {}).get("progress_url")
    if not progress_url:
        logger.warning(
            "Content migration for course %d had no progress_url — "
            "cannot confirm completion, assuming it was queued successfully.",
            dest_course_id,
        )
        return

    await _poll_migration(canvas, progress_url, poll_interval, timeout_seconds, on_wait)


async def _poll_migration(
    canvas: CanvasClient, progress_url: str, poll_interval: float, timeout_seconds: float,
    on_wait: Callable[[str | None, float], None] | None = None,
) -> None:
    """
    Poll a Canvas Progress object (from a content migration's progress_url)
    until it reports completed or failed, or timeout_seconds elapses. The
    time limit is measured on the clock, so slow Canvas answers count too.
    """
    start = time.monotonic()
    while True:
        data = await canvas.get_json(progress_url)

        state = (data or {}).get("workflow_state")
        if state == "completed":
            return
        if state == "failed":
            raise CourseCopyError(
                f"Content migration failed: {(data or {}).get('message', 'no message provided')}"
            )
        elapsed = time.monotonic() - start
        if elapsed >= timeout_seconds:
            raise CourseCopyError(
                f"Canvas had not finished the content copy after {timeout_seconds / 60:.0f} min "
                f"(still {state!r}); the tool stopped waiting. The copy may still finish on "
                "Canvas's side later."
            )
        if on_wait is not None:
            on_wait(state, elapsed)
        await asyncio.sleep(poll_interval)
