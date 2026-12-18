"""
The Catechism Assessment review as one job: read the term, the Catechism
blueprints and the term's THE-101/110/115 sections, then apply the rules
in ``checks``.

One blueprint's or section's failure is a row with an error and a
``warning`` event, never a failed job; only an unknown term fails it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.catechism_assessment.checks import (
    COURSE_NUMBERS,
    EXAM_NUMBERS,
    add_date_issues,
    add_peer_issues,
    blueprint_issues,
    expected_dates,
    format_local,
    section_issues,
)
from tools.catechism_assessment.service import (
    DEFAULT_CONCURRENCY,
    BlueprintData,
    CatechismService,
    Section,
    describe_error,
)

logger = logging.getLogger(__name__)

_FAILURES = (CanvasApiError, httpx.TransportError)


def _with_local_times(exam: dict | None) -> dict | None:
    """The exam summary plus its dates as Eastern time, for display."""
    if exam is None:
        return None
    return {**exam, **{f"{k}_local": format_local(exam.get(k)) for k in ("unlock_at", "due_at", "lock_at")}}


def build_blueprint_row(data: BlueprintData, *, term_section_ids: set[int], url: str) -> dict:
    """One Blueprints row: the exams, sync state, associations and issues (dates are added later)."""
    in_term = [i for i in data.associated_ids if i in term_section_ids]
    other = len(data.associated_ids) - len(in_term)
    row = {
        "course_id": data.course_id,
        "name": data.name,
        "course_code": data.course_code,
        "course_number": data.course_number,
        "campus": data.campus,
        "url": url,
        "last_sync_at": data.last_sync_at,
        "last_sync_local": format_local(data.last_sync_at),
        "unsynced_changes": data.unsynced_changes,
        "sections_this_term": len(in_term),
        "other_term_associations": other,
        "issues": blueprint_issues(
            data.exams,
            unsynced_changes=data.unsynced_changes, other_term_associations=other,
            modules=data.modules,
        ),
        "error": None,
    }
    for n in EXAM_NUMBERS:
        copies = data.exams.get(n) or []
        row[f"exam{n}"] = _with_local_times(copies[0] if copies else None)
    return row


def _failed_blueprint_row(course: dict, url: str, message: str) -> dict:
    """A Blueprints row for a blueprint that couldn't be read."""
    return {
        "course_id": course["id"], "name": course.get("name") or "",
        "course_code": course.get("course_code") or "", "course_number": None,
        "campus": "main", "url": url,
        "last_sync_at": None, "last_sync_local": "", "unsynced_changes": 0,
        "sections_this_term": 0, "other_term_associations": 0,
        "exam1": None, "exam2": None,
        "issues": [f"Could not check: {message}"], "error": message,
    }


def _section_row(section: Section, url: str, blueprint: dict | None) -> dict:
    """The parts of a Sections row known before the section is read."""
    return {
        "course_id": section.course_id,
        "name": section.name,
        "course_code": section.course_code,
        "sis_course_id": section.sis_course_id,
        "course_number": section.course_number,
        "campus": section.campus,
        "published": section.published,
        "url": url,
        "blueprint": (blueprint or {}).get("course_code") or (blueprint or {}).get("name") or "",
        "blueprint_id": (blueprint or {}).get("course_id"),
        "module_after": "",
        "exam1": None,
        "exam2": None,
        "issues": [],
        "error": None,
    }


@dataclass
class Review:
    """Everything one review read and judged, for the review's result and the update's plan."""

    term: dict
    expected: dict
    sections: list[Section]
    blueprint_rows: list[dict]
    section_rows: list[dict]
    # The blueprints' reads by course id (failed reads are absent).
    blueprint_data: dict[int, BlueprintData] = field(default_factory=dict)
    # The blueprint row each section is associated with, by section course id.
    by_course: dict[int, dict] = field(default_factory=dict)


def requested_courses(request_data: dict) -> tuple[str, ...]:
    """The course numbers a request covers ("courses" in the body; all three when absent)."""
    chosen = request_data.get("courses") or COURSE_NUMBERS
    return tuple(n for n in COURSE_NUMBERS if n in chosen)


async def collect_review(
    job: Job, request_data: dict, svc: CatechismService, *, desc: str = "Checking",
) -> Review:
    """
    Read the term, its Catechism blueprints and sections and apply the rules,
    emitting progress. Only the courses in ``request_data["courses"]`` are read.
    """
    term_id = int(request_data["term_id"])
    expected = expected_dates(request_data["dates"])
    courses = requested_courses(request_data)

    job.emit("start", message="Finding the term's sections and the blueprints...")
    term = await svc.get_term(term_id)
    sections = await svc.list_sections(term_id, courses)
    candidates = await svc.list_blueprint_candidates(courses)
    section_ids = {s.course_id for s in sections}

    # --- Blueprints ---------------------------------------------------------
    total = len(candidates) + len(sections)
    done = 0
    job.emit("progress", completed=0, total=total, pct=0, desc=f"{desc} blueprints")

    async def read_one_blueprint(course: dict) -> dict | None:
        """Read and check one candidate; a failure becomes an error row."""
        url = svc.course_url(course["id"])
        try:
            data = await svc.read_blueprint(course)
        except _FAILURES as exc:
            message = describe_error(exc)
            job.emit("warning", message=f"Could not read blueprint {course.get('name')}: {message}")
            return _failed_blueprint_row(course, url, message)
        if data is None:
            return None
        associations[data.course_id] = data.associated_ids
        blueprint_data[data.course_id] = data
        return build_blueprint_row(data, term_section_ids=section_ids, url=url)

    blueprint_rows: list[dict] = []
    associations: dict[int, list[int]] = {}
    blueprint_data: dict[int, BlueprintData] = {}
    tasks = [asyncio.ensure_future(read_one_blueprint(c)) for c in candidates]
    try:
        for coro in asyncio.as_completed(tasks):
            row = await coro
            done += 1
            if row is not None:
                blueprint_rows.append(row)
            job.emit("progress", completed=done, total=total,
                     pct=int(done / total * 100), desc=f"{desc} blueprints")
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
    add_date_issues(blueprint_rows, expected)
    add_peer_issues(blueprint_rows)
    blueprint_rows.sort(key=lambda b: (-b["sections_this_term"], b["course_code"] or b["name"]))

    # Which blueprint each section is associated with (a course has one at most).
    by_course: dict[int, dict] = {}
    for row in blueprint_rows:
        for course_id in associations.get(row["course_id"], []):
            by_course.setdefault(course_id, row)

    # --- Sections -----------------------------------------------------------
    async def read_one_section(section: Section) -> dict:
        """Read and check one section; a failure becomes an error row."""
        blueprint = by_course.get(section.course_id)
        row = _section_row(section, svc.course_url(section.course_id), blueprint)
        try:
            data = await svc.read_section(section)
        except _FAILURES as exc:
            message = describe_error(exc)
            job.emit("warning", message=f"Could not read {section.course_code}: {message}")
            row["error"] = message
            row["issues"] = [f"Could not check: {message}"]
            return row
        issues, facts = section_issues(
            number=section.course_number, campus=section.campus,
            expected=expected.get(section.campus), blueprint=blueprint, quizzes=data.quizzes,
            modules=data.modules, pages=data.pages, groups=data.groups,
        )
        row["issues"] = issues
        row["module_after"] = facts["module_after"]
        for n in EXAM_NUMBERS:
            row[f"exam{n}"] = _with_local_times(facts[f"exam{n}"])
        return row

    section_rows: list[dict] = []
    tasks = [asyncio.ensure_future(read_one_section(s)) for s in sections]
    try:
        for coro in asyncio.as_completed(tasks):
            section_rows.append(await coro)
            done += 1
            job.emit("progress", completed=done, total=total,
                     pct=int(done / total * 100), desc=f"{desc} sections")
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
    section_rows.sort(key=lambda s: (s["course_code"], s["course_id"]))
    return Review(
        term=term, expected=expected, sections=sections, blueprint_rows=blueprint_rows,
        section_rows=section_rows, blueprint_data=blueprint_data, by_course=by_course,
    )


async def run_catechism_review(job: Job, request_data: dict, *, canvas: CanvasClient) -> dict:
    """
    Review the Catechism Assessment setup for one term.

    ``request_data``: ``{"term_id", "dates": {"main"|"gaming": {"exam1"|"exam2":
    {"open", "close"}}}, "courses"?: ["101", ...]}`` with ISO dates (see
    ``schemas.ReviewRequest``).

    Returns ``{"term", "dates", "blueprints", "sections", "stats", "metrics"}``;
    ``GET /{id}/rows`` serves all but the stats and metrics.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)
    svc = CatechismService(canvas, account_id=settings.canvas_account_id,
                           concurrency=DEFAULT_CONCURRENCY)
    review = await collect_review(job, request_data, svc)
    term, blueprint_rows, section_rows = review.term, review.blueprint_rows, review.section_rows

    stats = {
        "blueprints": len(blueprint_rows),
        "blueprints_in_use": sum(1 for b in blueprint_rows if b["sections_this_term"]),
        "blueprints_with_issues": sum(1 for b in blueprint_rows if b["issues"]),
        "sections": len(section_rows),
        "sections_with_issues": sum(1 for s in section_rows if s["issues"]),
        "sections_unassociated": sum(1 for s in section_rows if not s["blueprint_id"]),
        "failed": sum(1 for r in blueprint_rows + section_rows if r["error"]),
    }
    for key, value in stats.items():
        metrics.record(key, value)
    logger.info("Catechism review %s for term %s: %s", job.id, term["id"], stats)
    return {
        "term": term,
        "dates": request_data["dates"],
        "blueprints": blueprint_rows,
        "sections": section_rows,
        "stats": stats,
        "metrics": metrics.snapshot(),
    }
