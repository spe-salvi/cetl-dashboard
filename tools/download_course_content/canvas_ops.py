"""
Canvas operations for download_course_content, built on the shared
``elearning_shared.clients.canvas_client.CanvasClient`` (httpx-based)
rather than the reference's own standalone httpx ``CanvasClient``.

``poll_export`` still preserves the reference's documented fix — a
bounded poll loop that raises ``ExportTimeoutError`` rather than
looping forever — see the module docstring on
``exceptions.ExportTimeoutError``.

``download_file`` uses the shared client's ``stream_to_file`` (added to
``elearning_shared.clients.canvas_client.CanvasClient`` as part of this
port — no raw-bytes streaming primitive existed there before) rather
than inventing a parallel auth mechanism.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.download_course_content.exceptions import ExportFailedError, ExportTimeoutError
from tools.download_course_content.models import Course

logger = logging.getLogger(__name__)


async def get_courses(canvas: CanvasClient, account_id: int, term_id: int) -> list[Course]:
    """
    Fetch all courses in the given account for the given term, skipping
    any entry missing an id or name. First step of every run.
    """
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/courses",
        params={"enrollment_term_id": term_id, "per_page": 100, "include[]": ["term"]},
    )
    # Canvas can send course_code as null (not just omit it), so fall
    # back on any falsy value rather than only a missing key.
    courses = [
        Course(id=r["id"], name=r["name"], course_code=r.get("course_code") or f"course_{r['id']}")
        for r in rows if r.get("id") and r.get("name")
    ]
    logger.info("Found %d courses for term %d.", len(courses), term_id)
    return courses


async def start_export(canvas: CanvasClient, course_id: int) -> tuple[int, str]:
    """
    Ask Canvas to start a Common Cartridge export of one course (a WRITE:
    it creates a content-export record in Canvas). Returns the export's
    id and the progress URL to poll.
    """
    data = await canvas.request_json(
        "POST", f"/api/v1/courses/{course_id}/content_exports",
        data={"export_type": "common_cartridge"},
    )
    return data["id"], data["progress_url"]


async def poll_export(
    canvas: CanvasClient,
    progress_url: str,
    poll_interval: float,
    timeout_seconds: float,
) -> None:
    """
    Poll until the export job is complete.

    Raises ExportFailedError if Canvas reports the job as failed, or
    ExportTimeoutError if the job hasn't finished within
    timeout_seconds — guards against a stuck export job blocking the
    whole run forever. This is a preserved historical fix: the
    reference's original ``poll_export`` had no timeout at all
    (``while True``), which could hang an entire run indefinitely via
    ``asyncio.gather`` if a single course's Canvas export got stuck in
    an intermediate state.
    """
    elapsed = 0.0
    while True:
        data = await canvas.get_json(progress_url)
        state = (data or {}).get("workflow_state")
        if state == "completed" or (data or {}).get("completion") == 100:
            return
        if state == "failed":
            raise ExportFailedError(f"Export failed: {(data or {}).get('message', state)}")
        if elapsed >= timeout_seconds:
            raise ExportTimeoutError(
                f"Export did not complete within {timeout_seconds:.0f}s "
                f"(last state: {state!r})."
            )
        await asyncio.sleep(poll_interval)
        elapsed += poll_interval


async def get_export_url(canvas: CanvasClient, course_id: int, export_id: int) -> str:
    """Look up a finished export and return the URL of its .imscc file, raising CanvasApiError if Canvas gave none."""
    data = await canvas.get_json(f"/api/v1/courses/{course_id}/content_exports/{export_id}")
    attachment = (data or {}).get("attachment")
    if not attachment or not attachment.get("url"):
        raise CanvasApiError("Export completed but no attachment URL was returned.")
    return attachment["url"]


async def download_file(canvas: CanvasClient, url: str, destination: Path) -> None:
    """Stream the export file to ``destination`` on disk without holding it in memory."""
    await canvas.stream_to_file(url, destination)
