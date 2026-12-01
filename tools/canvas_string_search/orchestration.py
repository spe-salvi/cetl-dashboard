"""
Top-level orchestration for canvas_string_search.

`run_string_search` is the job body the router submits to JobRegistry: it
fans the requested courses out concurrently, calls the service layer for
each one, emits progress events, and returns the rows + stats for the job.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings as shared_settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.canvas_string_search.config import settings as tool_settings
from tools.canvas_string_search.models import SearchType
from tools.canvas_string_search.service import string_find

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


async def run_string_search(
    job: Job,
    request_data: dict,
    *,
    canvas: CanvasClient,
) -> dict:
    """
    Search one or more Canvas courses for a string (or, in "library" mode,
    every configured library-link fragment) across assignments,
    discussions, pages, classic quizzes, new quizzes, module links, and
    announcements.

    Courses run concurrently, bounded by ``concurrency``. Within a course,
    "library" mode runs its search terms one after another, and each term
    re-fetches the course's items — matching the reference tool's one
    string_find call per library term.

    A course whose SIS ID doesn't resolve is not fatal — it's recorded as
    not-found and the rest of the batch continues. A course whose Canvas
    calls fail outright (e.g. a 403, or a 5xx or network timeout that
    outlasted retries) is
    recorded as failed, also without aborting the batch.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    account_id = request_data.get("account_id") or shared_settings.canvas_account_id
    # A SIS ID pasted twice would otherwise be searched twice and its rows doubled.
    course_sis_ids: list[str] = list(dict.fromkeys(request_data["course_sis_ids"]))
    search_type = SearchType(request_data.get("search_type", SearchType.STRING.value))
    search_string = request_data.get("search_string", "")
    concurrency = request_data.get("concurrency", DEFAULT_CONCURRENCY)

    search_terms = (
        tool_settings.library_search_strings if search_type is SearchType.LIBRARY
        else [search_string]
    )

    job.emit(
        "start",
        message=f"Searching {len(course_sis_ids)} course(s) for "
                 f"{'the library link fragments' if search_type is SearchType.LIBRARY else 'a string'}...",
    )

    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    total = len(course_sis_ids)
    all_rows: list[dict] = []
    not_found: list[str] = []
    failed: dict[str, str] = {}

    async def search_one_course(sis_id: str) -> None:
        """Run every search term against one course, then record its outcome and emit progress."""
        nonlocal completed
        course_rows: list[dict] = []
        course_found_any = False
        try:
            async with semaphore:
                for term in search_terms:
                    found, rows = await string_find(
                        canvas, account_id=account_id, find_string=term, course_sis_id=sis_id,
                    )
                    if found:
                        course_found_any = True
                        course_rows.extend(r.to_row() for r in rows)
        except (CanvasApiError, httpx.TransportError) as exc:
            logger.warning("canvas_string_search: course %s failed: %s", sis_id, exc)
            failed[sis_id] = str(exc) or exc.__class__.__name__
        else:
            all_rows.extend(course_rows)
            if not course_found_any:
                not_found.append(sis_id)
        completed += 1
        job.emit(
            "progress", completed=completed, total=total,
            pct=round(completed * 100 / total) if total else 100,
            desc=f"Searched {completed}/{total} course(s)",
        )

    if course_sis_ids:
        await asyncio.gather(*[search_one_course(sis_id) for sis_id in course_sis_ids])

    stats = {
        "search_type": search_type.value,
        "search_terms": search_terms,
        "courses_requested": total,
        "courses_found": total - len(not_found) - len(failed),
        "courses_not_found": sorted(not_found),
        "courses_failed": sorted(failed),
        "items_found": len(all_rows),
    }
    metrics.record("courses_requested", total)
    metrics.record("items_found", len(all_rows))

    if not_found:
        job.emit(
            "warning",
            message=f"{len(not_found)} of {total} course(s) could not be found by SIS ID: "
                     f"{', '.join(sorted(not_found))}",
        )
    if failed:
        job.emit(
            "warning",
            message=f"{len(failed)} of {total} course(s) could not be searched because Canvas "
                     f"returned an error: "
                     + "; ".join(f"{sis} ({err})" for sis, err in sorted(failed.items())),
        )

    logger.info(
        "canvas_string_search %s complete: %d/%d courses found, %d matching item(s)",
        job.id, stats["courses_found"], total, len(all_rows),
    )

    return {"rows": all_rows, "stats": stats, "metrics": metrics.snapshot()}
