"""
Core service for canvas_string_search.

Searches a Canvas course's assignments, discussions, pages, classic
quizzes, new quizzes, module external-links, and announcements for a
target string in the item's title or description/body/message.

Ported from the reference tool with no logic changes to the matching
rules (case-insensitive; checks both raw HTML and HTML-stripped text,
since a term embedded across tag boundaries or in an href can appear in
one but not the other; reports whether the match was in the title, the
description, or both; counts occurrences via the max of the two text
forms). The reference used Python threads with locks/queues for
concurrency; this port uses `asyncio.gather` against the shared async
CanvasClient instead — the per-item search functions are pure (no
shared mutable state), so no lock is needed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.canvas_string_search.models import MatchRow

logger = logging.getLogger(__name__)


async def resolve_course_id(
    canvas: CanvasClient, *, account_id: int, sis_course_id: str,
) -> int | None:
    """
    Resolve a SIS course ID to a numeric Canvas course ID.

    Returns None (rather than raising) if the course doesn't exist — a
    bad SIS ID in a multi-course batch is a normal, expected outcome
    (reported as course_found=False for that course), not a run-aborting
    error.
    """
    # Canvas wants the SIS ID URL-encoded; a raw "/", "?" or "#" would
    # otherwise change which URL is requested.
    encoded = quote(sis_course_id, safe="")
    path = f"/api/v1/accounts/{account_id}/courses/sis_course_id:{encoded}"
    try:
        data = await canvas.get_json(path)
    except CanvasApiError as exc:
        if exc.status_code == 404:
            return None
        raise
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return int(data["id"])


async def fetch_course_items(canvas: CanvasClient, course_id: int) -> dict[str, list]:
    """
    Fetch all 7 searchable item types for a course concurrently.

    A single endpoint failing (e.g. the New Quizzes API not enabled on
    this Canvas instance) does not abort the others — it's logged and
    that item type contributes zero items, matching the reference
    tool's behavior.
    """
    endpoints = {
        "assignments": ("/api/v1/courses/{cid}/assignments", {}),
        "discussions": ("/api/v1/courses/{cid}/discussion_topics", {}),
        "pages": ("/api/v1/courses/{cid}/pages", {"include[]": "body"}),
        "classic_quizzes": ("/api/v1/courses/{cid}/quizzes", {}),
        "new_quizzes": ("/api/quiz/v1/courses/{cid}/quizzes", {}),
        "modules": ("/api/v1/courses/{cid}/modules", {"include[]": "items"}),
        "announcements": ("/api/v1/announcements", {"context_codes[]": f"course_{course_id}"}),
    }

    async def fetch_one(key: str, path_template: str, params: dict) -> tuple[str, list]:
        """Fetch every page of one item type, returning an empty list if Canvas errors."""
        path = path_template.format(cid=course_id)
        try:
            items = await canvas.get_paginated_json(path, params=params or None)
            return key, items
        except CanvasApiError as exc:
            logger.warning("fetch_course_items: %s failed for course %d: %s", key, course_id, exc)
            return key, []

    results = await asyncio.gather(
        *[fetch_one(key, tmpl, params) for key, (tmpl, params) in endpoints.items()]
    )
    return dict(results)


def _strip_html(html: str) -> str:
    """Strip HTML tags, returning plain text. Returns '' on failure."""
    try:
        return BeautifulSoup(html, "html.parser").get_text()
    except Exception:
        return ""


def linkify(text: str) -> str:
    """Convert plain-text URLs into clickable HTML anchor tags."""
    return re.sub(
        r"(https?://\S+)",
        r'<a href="\1" target="_blank">\1</a>',
        text,
    )


def _match_row(
    *,
    course_sis_id: str,
    course_id: int,
    search_term: str,
    description: str | None,
    title: str | None,
    name: str | None,
    item_type: str,
    url: str | None,
) -> MatchRow | None:
    """
    Test whether search_term appears in description or title. Returns a
    MatchRow if it does, else None.
    """
    if not description and not title:
        return None

    term = search_term.lower()
    desc_html = (description or "").lower()
    desc_text = _strip_html(description or "").lower()
    title_lower = (title or "").lower()

    in_desc = term in desc_html or term in desc_text
    in_title = term in title_lower
    if not (in_desc or in_title):
        return None

    if in_desc and in_title:
        location = "Description,Title"
    elif in_desc:
        location = "Description"
    else:
        location = "Title"

    count = max(desc_html.count(term), desc_text.count(term)) + title_lower.count(term)

    # Canvas can send null names/URLs; coerce so the row still validates
    # against MatchRowResponse when the results are served.
    return MatchRow(
        course_sis_id=course_sis_id, course_id=course_id, item_name=name or "",
        item_type=item_type, item_url=url or "", search_term=search_term,
        string_in=location, num_appears=count,
    )


def search_items_in_course(
    *,
    course_sis_id: str,
    course_id: int,
    search_term: str,
    items: dict[str, list],
    canvas_base_url: str = "",
) -> list[MatchRow]:
    """
    Search every fetched item for one course against one search term.

    `canvas_base_url` is only used to build a full link for New Quizzes,
    whose API response has no `html_url` of its own.
    """
    rows: list[MatchRow] = []

    def add(row: MatchRow | None) -> None:
        """Keep a row only when the item actually matched."""
        if row is not None:
            rows.append(row)

    for item in items.get("assignments", []):
        if item.get("is_quiz_assignment") or "discussion_topic" in (item.get("submission_types") or []):
            continue
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("description", ""), title=item.get("name", ""),
            name=item.get("name", ""), item_type="Assignment", url=item.get("html_url", ""),
        ))

    for item in items.get("discussions", []):
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("message", ""), title=item.get("title", ""),
            name=item.get("title", ""), item_type="Discussion", url=item.get("html_url", ""),
        ))

    for item in items.get("pages", []):
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("body", ""), title=item.get("title", ""),
            name=item.get("title", ""), item_type="Page", url=item.get("html_url", ""),
        ))

    for item in items.get("classic_quizzes", []):
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("description", ""), title=item.get("title", ""),
            name=item.get("title", ""), item_type="Classic Quiz", url=item.get("html_url", ""),
        ))

    for item in items.get("new_quizzes", []):
        # A New Quiz's id is its assignment id, so the assignment page is its link.
        url = item.get("html_url") or (
            f"{canvas_base_url.rstrip('/')}/courses/{course_id}/assignments/{item.get('id', '')}"
            if canvas_base_url else f"courses/{course_id}/assignments/{item.get('id', '')}"
        )
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("instructions", ""), title=item.get("title", ""),
            name=item.get("title", ""), item_type="New Quiz", url=url,
        ))

    for module in items.get("modules", []):
        for item in module.get("items") or []:
            if item.get("type") != "ExternalUrl":
                continue
            add(_match_row(
                course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
                description=None, title=item.get("title", ""),
                name=item.get("title", ""), item_type="Link", url=item.get("html_url", ""),
            ))

    for item in items.get("announcements", []):
        add(_match_row(
            course_sis_id=course_sis_id, course_id=course_id, search_term=search_term,
            description=item.get("message", ""), title=item.get("title", ""),
            name=item.get("title", ""), item_type="Announcement", url=item.get("html_url", ""),
        ))

    return rows


async def string_find(
    canvas: CanvasClient, *, account_id: int, find_string: str, course_sis_id: str,
) -> tuple[bool, list[MatchRow]]:
    """
    Search one Canvas course for all occurrences of find_string.

    Returns (course_found, rows). course_found is False when the SIS ID
    doesn't resolve to a course — the caller decides what that means for
    the run (a single failed lookup in a multi-course batch is not fatal).
    """
    course_id = await resolve_course_id(canvas, account_id=account_id, sis_course_id=course_sis_id)
    if course_id is None:
        logger.warning("string_find: course not found for SIS ID %s", course_sis_id)
        return False, []

    items = await fetch_course_items(canvas, course_id)
    rows = search_items_in_course(
        course_sis_id=course_sis_id, course_id=course_id, search_term=find_string, items=items,
        canvas_base_url=canvas.base_url,
    )

    # Dedupe — an item could theoretically be yielded more than once if
    # Canvas's pagination overlaps a page boundary; matches the reference
    # tool's defensive drop_duplicates() on the final DataFrame.
    seen = set()
    deduped = []
    for row in rows:
        key = (row.course_id, row.item_type, row.item_name, row.item_url, row.search_term, row.string_in)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)

    return True, deduped
