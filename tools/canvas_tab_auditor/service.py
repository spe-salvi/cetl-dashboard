"""
Core service for the Canvas tab auditor.

Everything the reference tool's own ``rate_limiter.py``, ``api_client.py``
retry/backoff, and pagination handled itself is dropped here in favor of
``elearning_shared.clients.CanvasClient`` — it already retries transient
failures and unwraps Canvas's paginated responses (including the
envelope-wrapped ones, since 2D). What's left is genuinely tool-specific:
listing every course in the account, checking one course's tabs, and
running that check across many courses at once without overwhelming
Canvas or the event loop.

Concurrency
-----------
This tool audits every course in the account — hundreds, potentially
thousands — unlike ``accommodations_audit``'s narrower per-course or
per-user scopes. ``CanvasClient`` doesn't impose its own concurrency
ceiling (by design — different tools have different needs), so this
service brings its own ``asyncio.Semaphore``, same as the reference
tool did.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.canvas_tab_auditor.models import AuditResult, CourseInfo, ToolStatus

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


class TabAuditService:
    """Lists courses and checks each one's tabs for a named tool."""

    def __init__(
        self,
        canvas: CanvasClient,
        *,
        account_id: int,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> None:
        """Keep the Canvas client and account, and create the semaphore that caps parallel tab checks."""
        self._canvas = canvas
        self._account_id = account_id
        self._semaphore = asyncio.Semaphore(concurrency)

    async def list_courses(self, term_ids: list[int] | None = None) -> list[CourseInfo]:
        """
        Fetch every course in the account, optionally filtered by term.

        No workflow-state filter is applied — every course regardless of
        published/concluded/deleted status, matching the reference
        tool's deliberate choice to audit everything rather than only
        active courses. Not cached: this is a bulk account-wide scan,
        not the kind of repeated point lookup the courses cache
        namespace is for.
        """
        raw = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={"per_page": 100},
        )

        courses = []
        for data in raw:
            if term_ids and data.get("enrollment_term_id") not in term_ids:
                continue
            courses.append(CourseInfo(
                course_id=data["id"],
                sis_id=data.get("sis_course_id") or "N/A",
                course_name=data.get("name") or "Unknown",
                course_code=data.get("course_code") or "N/A",
            ))

        logger.info(
            "list_courses: %d course(s)%s",
            len(courses),
            f" (filtered to terms {term_ids})" if term_ids else "",
        )
        return courses

    async def check_course_tool(self, course_id: int, tool_name: str) -> bool | None:
        """
        Return True/False if the course's tabs were readable, None on error.

        None (rather than raising) is deliberate — one course failing to
        respond shouldn't abort an account-wide audit; it's recorded as
        an ERROR row instead, same as the reference tool.
        """
        try:
            tabs = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{course_id}/tabs"
            )
        # The shared client re-raises httpx.TransportError (timeouts, dropped
        # connections) once its retries run out; it isn't a CanvasApiError.
        except (CanvasApiError, httpx.TransportError) as exc:
            logger.warning("check_course_tool: course %d: %s", course_id, exc)
            return None

        return any(tab.get("label") == tool_name for tab in tabs)

    async def _audit_one(self, course: CourseInfo, tool_name: str) -> AuditResult:
        """Check one course (waiting for a free semaphore slot first) and wrap the answer as an AuditResult."""
        async with self._semaphore:
            enabled = await self.check_course_tool(course.course_id, tool_name)

        if enabled is None:
            return AuditResult(
                course=course, status=ToolStatus.ERROR,
                error=f"Failed to check tabs for course {course.course_id}",
            )
        return AuditResult(
            course=course,
            status=ToolStatus.ENABLED if enabled else ToolStatus.DISABLED,
        )

    async def audit_courses(
        self, courses: list[CourseInfo], tool_name: str,
    ) -> AsyncIterator[AuditResult]:
        """
        Yield an ``AuditResult`` per course as each check completes.

        Results are NOT yielded in the input order — courses complete
        whenever their turn through the semaphore finishes, which is
        the whole point of running them concurrently. Callers that need
        a stable order should sort the collected results afterward
        (the Excel report does, by course name).

        If the caller stops consuming early (e.g. the enclosing job is
        cancelled), every task still in flight is cancelled and awaited
        in the ``finally`` block below — otherwise they'd keep running
        as orphaned background tasks, silently burning Canvas API calls
        for a run nobody's watching anymore.
        """
        tasks = [
            asyncio.ensure_future(self._audit_one(course, tool_name))
            for course in courses
        ]
        try:
            for coro in asyncio.as_completed(tasks):
                yield await coro
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
