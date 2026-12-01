"""
Core matching logic for ms_lti_report.

Detects Microsoft OneNote / Office 365 LTI usage across three course
surfaces — visible tabs, module items, and external-tool assignments —
ported from the reference's src/api/{tabs,items,assignments}.py
detection rules (unchanged: same label/URL substring checks).

Per explicit user approval, this migration fetches each course's tabs,
modules+items, and assignments concurrently (one asyncio.gather per
course) rather than the reference's three fully separate passes over
the term (search_tabs/search_items/search_assignments), each of which
independently re-fetched the whole course list from scratch. The
detection rules themselves are unchanged — only the redundant
course-listing is eliminated.
"""

from __future__ import annotations

import asyncio
import logging

from elearning_shared.clients.canvas_client import CanvasClient

logger = logging.getLogger(__name__)


def _check_tabs(tabs: list[dict]) -> set[str]:
    """Return the Microsoft types found in a course's navigation tabs.

    Only tabs students can see (``visibility == "public"``) count; a label
    containing "class notebook"/"onenote" is a OneNote tab, "office 365" an Office tab.
    """
    found: set[str] = set()
    for tab in tabs or []:
        if tab.get("visibility") != "public":
            continue
        label = (tab.get("label") or "").lower()
        if "class notebook" in label or "onenote" in label:
            found.add("OneNote Tab")
        if "office 365" in label:
            found.add("Office Tab")
    return found


def _check_items(items: list[dict]) -> set[str]:
    """Return the Microsoft types found in one module's items.

    Only ``ExternalTool`` items count; the launch URL is checked for
    "onenote" and "office" substrings.
    """
    found: set[str] = set()
    for item in items or []:
        if item.get("type") != "ExternalTool":
            continue
        url = (item.get("external_url") or "").lower()
        if "onenote" in url:
            found.add("OneNote Item")
        if "office" in url:
            found.add("Office Item")
    return found


def _check_assignments(assignments: list[dict]) -> set[str]:
    """Return the Microsoft types found in a course's assignments.

    Only assignments submitted through an external tool count; the tool's
    launch URL is checked for "onenote" and "office365" substrings.
    """
    found: set[str] = set()
    for a in assignments or []:
        if "external_tool" not in (a.get("submission_types") or []):
            continue
        # Canvas can send the tag with "url": null, so guard the value itself.
        url = ((a.get("external_tool_tag_attributes") or {}).get("url") or "").lower()
        if "onenote" in url:
            found.add("OneNote Assignment")
        if "office365" in url:
            found.add("Office Assignment")
    return found


async def _fetch_tab_types(canvas: CanvasClient, course_id: int) -> set[str]:
    """Fetch one course's tabs from Canvas and return the Microsoft types found in them."""
    tabs = await canvas.get_paginated_json(f"/api/v1/courses/{course_id}/tabs")
    return _check_tabs(tabs)


async def _fetch_item_types(canvas: CanvasClient, course_id: int) -> set[str]:
    """Fetch every module in a course, then each module's items, and return the Microsoft types found.

    Modules are walked one at a time (one items request per module).
    """
    modules = await canvas.get_paginated_json(f"/api/v1/courses/{course_id}/modules")
    found: set[str] = set()
    for module in modules or []:
        module_id = module.get("id")
        if module_id is None:
            continue
        items = await canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/modules/{module_id}/items"
        )
        found |= _check_items(items)
    return found


async def _fetch_assignment_types(canvas: CanvasClient, course_id: int) -> set[str]:
    """Fetch one course's assignments from Canvas and return the Microsoft types found in them."""
    assignments = await canvas.get_paginated_json(f"/api/v1/courses/{course_id}/assignments")
    return _check_assignments(assignments)


async def scan_course(canvas: CanvasClient, course: dict) -> list[dict]:
    """
    Check one course's tabs, module items, and assignments for Microsoft
    OneNote/Office 365 LTI usage, concurrently. Returns one row per
    detected type: {"course_id" (SIS), "type_name"}.
    """
    course_id = course.get("id")
    sis_course_id = course.get("sis_course_id")

    tab_types, item_types, assignment_types = await asyncio.gather(
        _fetch_tab_types(canvas, course_id),
        _fetch_item_types(canvas, course_id),
        _fetch_assignment_types(canvas, course_id),
    )

    all_types = tab_types | item_types | assignment_types
    return [
        {"course_id": sis_course_id, "type_name": type_name}
        for type_name in sorted(all_types)
    ]
