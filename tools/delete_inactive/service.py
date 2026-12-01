"""
Core service for delete_inactive.

Ported from the reference's ``app/canvas_client.py`` (the course-fetch and
sub-term-filtering logic) with no behavior changes to the regex helpers or
the filtering rules themselves. Two things changed in the port:

- The reference's own aiohttp-based ``CanvasClient`` is not carried over —
  this uses ``elearning_shared.clients.canvas_client.CanvasClient``
  instead, same as every other tool in this migration.
- The reference's code comment claiming "httpx percent-encodes [] so we
  embed the query string in the path" does not apply to the shared
  client: it's confirmed (by grep across the codebase — several already-
  shipped tools pass ``params={"state[]": "inactive"}`` directly) that
  httpx does not percent-encode literal bracket keys in a params dict.
  ``get_inactive_enrollments`` below uses a plain params dict.

``parse_cutoff`` and ``CUTOFF_LOCAL_TZ`` are ported from the sibling
delete_inactive_late reference tool's main.py — folded in here rather
than built as a separate tool, since delete_inactive_late shared this
module's course-fetch/filter logic and term_config near verbatim. See
models.py's module docstring and docs/HISTORY.md for the merge
rationale.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from elearning_shared.clients.canvas_client import CanvasClient

from tools.delete_inactive.exceptions import CutoffParseError, UnknownTermKeyError
from tools.delete_inactive.term_config import ORGS_SUB_ACCOUNT_ID, TermDefinition, TERM_DEFINITIONS

# Bare cutoff date/datetime inputs with no explicit UTC offset are assumed
# to be in this timezone — ported from the delete_inactive_late reference's
# main.py (LOCAL_TZ). Change this if the institution is in a different one.
CUTOFF_LOCAL_TZ = ZoneInfo("America/New_York")


def parse_cutoff(raw: str) -> datetime:
    """
    Parse a cutoff string to a tz-aware UTC datetime.

    Accepted formats (ported from the reference's main.py):
        2026-05-12                      -> midnight CUTOFF_LOCAL_TZ
        2026-05-12T17:00:00             -> CUTOFF_LOCAL_TZ
        2026-05-12T17:00:00-04:00       -> explicit offset, used as-is
        2026-05-12T21:00:00Z            -> UTC

    Raises CutoffParseError on invalid input.
    """
    s = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise CutoffParseError(
            f"Cannot parse cutoff {raw!r}. Use ISO 8601: e.g. 2026-05-12, "
            f"2026-05-12T17:00:00, or 2026-05-12T17:00:00-04:00."
        ) from exc

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CUTOFF_LOCAL_TZ)

    return dt.astimezone(timezone.utc)

# Matches the numeric course code within a SIS course ID.
# e.g. "202650-HST-105-OL-1A"  → 105
#      "202650-THE-631-OL-A"   → 631
#      "202650GM-CAT-800-A-DM" → 800
_COURSE_NUMBER_RE = re.compile(r"^\d{6}[A-Z0-9]*-[A-Z]{2,4}-(\d{3,4})", re.IGNORECASE)

_PREFIX_EXTRACT_RE = re.compile(r"^\d{6}([A-Z0-9]*)-", re.IGNORECASE)

_GT_SUBSESSION_RE = re.compile(r"-T[12]-", re.IGNORECASE)


def _extract_course_number(sis_course_id: str | None) -> int | None:
    """Return the numeric course code from a SIS course ID, or None if unparseable."""
    if not sis_course_id:
        return None
    match = _COURSE_NUMBER_RE.match(sis_course_id)
    return int(match.group(1)) if match else None


def _extract_prefix(sis_course_id: str | None) -> str:
    """Return the prefix code between the 6-digit term code and first hyphen. e.g. '202530GT-THE-631-OL-A' -> 'GT', '202530-THE-101-A' -> ''."""
    if not sis_course_id:
        return ""
    m = _PREFIX_EXTRACT_RE.match(sis_course_id)
    return m.group(1).upper() if m else ""


def _is_gt_subsession(sis_course_id: str | None) -> bool:
    """True for a GT-T1 or GT-T2 on-ground sub-session course — these belong to their own sub-terms, not grad-online-1."""
    if not sis_course_id:
        return False
    return _extract_prefix(sis_course_id) == "GT" and bool(_GT_SUBSESSION_RE.search(sis_course_id))


def _course_number_in_range(sis_course_id: str | None, min_num: int | None, max_num: int | None) -> bool:
    """
    True if the course number extracted from sis_course_id falls within
    [min_num, max_num] (both bounds inclusive, None = unbounded).
    Courses whose SIS ID can't be parsed are excluded (False) so they
    don't silently end up in the wrong sub-term bucket.
    """
    number = _extract_course_number(sis_course_id)
    if number is None:
        return False
    if min_num is not None and number < min_num:
        return False
    if max_num is not None and number > max_num:
        return False
    return True


def resolve_term(term_key: str) -> TermDefinition:
    """Look up a term key in TERM_DEFINITIONS. Raises UnknownTermKeyError (listing valid keys) if the key is unknown."""
    term_def = TERM_DEFINITIONS.get(term_key)
    if term_def is None:
        available = ", ".join(TERM_DEFINITIONS.keys())
        raise UnknownTermKeyError(f"Unknown term key '{term_key}'. Available keys: {available}")
    return term_def


class DeleteInactiveService:
    """Fetches and filters the courses/enrollments for one delete_inactive run."""

    def __init__(self, canvas: CanvasClient, *, account_id: int) -> None:
        """Bind the service to a Canvas client and the root account whose courses are searched."""
        self._canvas = canvas
        self._account_id = account_id

    async def get_courses_for_term(self, term_def: TermDefinition) -> list[dict[str, Any]]:
        """
        Fetch the courses in scope for one TermDefinition, applying its
        client-side sub-term filters.

        Dispatches to a sub-account fetch when the definition is
        account-scoped (e.g. "orgs"), otherwise to a term fetch, then
        appends org courses too when include_orgs is set.
        """
        if term_def.sub_account_id is not None:
            courses = await self.get_courses_by_account(term_def.sub_account_id)
        else:
            courses = await self._get_courses_by_term(term_def)

        if term_def.include_orgs:
            courses = courses + await self.get_courses_by_account(ORGS_SUB_ACCOUNT_ID)

        return courses

    async def _get_courses_by_term(self, term_def: TermDefinition) -> list[dict[str, Any]]:
        """
        Fetch courses for a Canvas enrollment term and apply client-side
        sub-term filters.

        Prefix filters (include_prefixes, gt_subsession) and no-prefix
        filters (include_no_prefix, no_prefix_must_contain,
        no_prefix_exclude_containing) are combined — a course is kept if
        it passes EITHER the prefix rules OR the no-prefix rules, not
        both. See term_config.py's TermDefinition docstring for the
        no-prefix qualifier semantics.
        """
        params: dict[str, Any] = {"enrollment_term_id": term_def.canvas_term_id, "per_page": 100}
        if term_def.search_term:
            params["search_term"] = term_def.search_term

        courses = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses", params=params,
        )

        if term_def.exclude_search_terms:
            courses = [
                c for c in courses
                if not any(
                    excl in (c.get("sis_course_id") or "") or excl in c.get("name", "")
                    for excl in term_def.exclude_search_terms
                )
            ]

        if term_def.min_course_number is not None or term_def.max_course_number is not None:
            courses = [
                c for c in courses
                if _course_number_in_range(
                    c.get("sis_course_id"), term_def.min_course_number, term_def.max_course_number,
                )
            ]

        if term_def.include_prefixes or term_def.gt_subsession or term_def.include_no_prefix:
            filtered: list[dict[str, Any]] = []

            for c in courses:
                sis = c.get("sis_course_id")
                pre = _extract_prefix(sis)

                if term_def.include_prefixes and pre in term_def.include_prefixes:
                    if pre == "GT" and _is_gt_subsession(sis):
                        # GT subsession courses belong to summer-gt-1/2, not here.
                        pass
                    else:
                        filtered.append(c)
                    continue

                if term_def.gt_subsession and pre == "GT":
                    if re.search(f"-{term_def.gt_subsession}-", sis or "", re.IGNORECASE):
                        filtered.append(c)
                    continue

                if term_def.include_no_prefix and pre == "" and sis:
                    if term_def.no_prefix_must_contain:
                        if any(s in sis for s in term_def.no_prefix_must_contain):
                            filtered.append(c)
                    elif term_def.no_prefix_exclude_containing:
                        if not any(s in sis for s in term_def.no_prefix_exclude_containing):
                            filtered.append(c)
                    else:
                        filtered.append(c)

            courses = filtered

        return courses

    async def get_courses_by_account(self, account_id: int) -> list[dict[str, Any]]:
        """Fetch all courses from a sub-account, excluding any course with no SIS ID. Used for student org / college courses."""
        courses = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{account_id}/courses", params={"per_page": 100},
        )
        return [c for c in courses if c.get("sis_course_id")]

    async def get_inactive_enrollments(self, course_id: int) -> list[dict[str, Any]]:
        """
        Fetch all inactive enrollments in a course, across every role
        (students, teachers, TAs, observers, designers, etc.) — role
        filtering down to only rollback-safe rows happens in
        models.filter_targetable(), not here.
        """
        return await self._canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/enrollments",
            params={"state[]": "inactive", "per_page": 100},
        )

    async def delete_enrollment(self, course_id: int, enrollment_id: int) -> None:
        """Permanently delete one enrollment via Canvas's ?task=delete conclude/delete endpoint. Irreversible via the API — recovery relies on the rollback CSV."""
        await self._canvas.request_json(
            "DELETE", f"/api/v1/courses/{course_id}/enrollments/{enrollment_id}",
            params={"task": "delete"},
        )
