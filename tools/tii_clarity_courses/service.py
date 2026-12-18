"""
Core matching logic for tii_clarity_courses.

Searches a course's assignments for the two known Turnitin Clarity LTI
launch URLs (Writing Clarity / Standard Clarity) and reports one row per
matching assignment. Pure functions, no job/HTTP concerns — ported from
the reference's app/service.py, adapted to the shared async CanvasClient
(the reference used a sync requests-based client + ThreadPoolExecutor;
per explicit user approval, this migration converts to asyncio.gather
bounded by a semaphore, matching canvas_string_search's precedent, since
this tool's Canvas I/O is pure REST with no scraping involved).
"""

from __future__ import annotations

import logging

from elearning_shared.clients.canvas_client import CanvasClient

logger = logging.getLogger(__name__)

WRITING_CLARITY_URL = "https://lti.int.turnitin.com/launch/athena"
STANDARD_CLARITY_URL = "https://lti.int.turnitin.com/launch/lfw"
VALID_CLARITY_URLS = {WRITING_CLARITY_URL, STANDARD_CLARITY_URL}

# Canvas defaults to 10 items per page; asking for 100 cuts the number of
# requests for big terms roughly tenfold.
PER_PAGE = 100


async def fetch_and_filter(canvas: CanvasClient, course: dict) -> list[dict]:
    """
    Fetch assignments for one course and return rows for any Turnitin
    Clarity (Writing or Standard) external-tool assignments found.

    Each row: {"assignment_id", "course_id" (SIS), "assignment_name",
    "clarity_type", "course_url", "assignment_url"}. The URLs point at the
    Canvas instance ``canvas`` talks to.
    """
    course_id = course.get("id")
    sis_course_id = course.get("sis_course_id")
    course_url = f"{canvas.base_url}/courses/{course_id}"
    rows: list[dict] = []

    assignments = await canvas.get_paginated_json(
        f"/api/v1/courses/{course_id}/assignments",
        params={"per_page": PER_PAGE},
    )

    for assignment in assignments:
        url = (assignment.get("external_tool_tag_attributes") or {}).get("url")
        if (
            "external_tool" in (assignment.get("submission_types") or [])
            and url in VALID_CLARITY_URLS
        ):
            rows.append({
                "assignment_id": assignment.get("id"),
                "course_id": sis_course_id,
                "assignment_name": assignment.get("name"),
                "clarity_type": (
                    "Writing Clarity" if url == WRITING_CLARITY_URL
                    else "Standard Clarity"
                ),
                "course_url": course_url,
                "assignment_url": f"{course_url}/assignments/{assignment.get('id')}",
            })

    return rows
