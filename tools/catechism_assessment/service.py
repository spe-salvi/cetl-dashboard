"""
Canvas reads for the Catechism Assessment review. Read-only: every call
here is a GET.

What is fetched
---------------
- The term (name and dates), to tell whether the exam dates are this term's.
- The term's THE-101/110/115 sections: one account course listing. GK
  dual-enrollment sections (``-GK``) are left out: they don't take the exams.
- The Catechism blueprints: blueprint courses found by searching "THE-1",
  keeping those that hold a "CCC Assessment Exam" quiz and aren't named
  "archived" or sandboxes ("SND-..."). Per blueprint: its CCC exam
  quizzes, its sync state (last sync, unsynced changes), its associated
  courses and its modules (5 calls).
- Per section: its CCC exam quizzes, modules, Catechism pages and
  assignment groups with their assignments (4 calls).

Blueprints are found rather than listed by name because there are more
than the three of the Scribe guide (Fall 2026: on-ground, Gaming and
term-specific online blueprints, ten with the exams).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.catechism_assessment.checks import (
    COURSE_NUMBERS,
    INFO_PAGE_TITLE,
    campus_of,
    course_number,
    exam_number,
    group_exams,
    is_gk,
    is_sandbox,
    section_number,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20

# Matches every THE-101/110/115 course and blueprint (and a few others,
# filtered out locally): Canvas's search_term looks at name, code and SIS id.
SEARCH_TERM = "THE-1"
EXAM_SEARCH = "CCC Assessment"


class TermNotFound(ValueError):
    """The requested term id doesn't exist in the account."""


@dataclass
class Section:
    """A THE-101/110/115 section in the term, from the account course listing."""

    course_id: int
    name: str
    course_code: str
    sis_course_id: str
    course_number: str
    published: bool
    campus: str


@dataclass
class BlueprintData:
    """What one blueprint's reads returned, before any rule is applied."""

    course_id: int
    name: str
    course_code: str
    course_number: str | None
    campus: str
    exams: dict[int, list[dict]] = field(default_factory=dict)
    last_sync_at: str | None = None
    unsynced_changes: int = 0
    associated_ids: list[int] = field(default_factory=list)
    # {"id", "course_code", "name", "term_name"} per associated course.
    associated: list[dict] = field(default_factory=list)
    modules: list[dict] = field(default_factory=list)


@dataclass
class SectionData:
    """What one section's reads returned."""

    quizzes: list[dict]
    modules: list[dict]
    pages: list[dict]
    groups: list[dict]


def describe_error(exc: Exception) -> str:
    """A short message for a per-course failure, for the report."""
    detail = str(exc)
    if isinstance(exc, CanvasApiError):
        return detail or type(exc).__name__
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


class CatechismService:
    """Reads the term, the Catechism blueprints and the sections, with bounded concurrency."""

    def __init__(
        self, canvas: CanvasClient, *, account_id: int, concurrency: int = DEFAULT_CONCURRENCY,
    ) -> None:
        """Store the client and account and cap how many courses are read at once."""
        self._canvas = canvas
        self._account_id = account_id
        self._semaphore = asyncio.Semaphore(concurrency)

    def course_url(self, course_id: int) -> str:
        """The course's page in Canvas."""
        return f"{self._canvas.base_url}/courses/{course_id}"

    async def get_term(self, term_id: int) -> dict:
        """The term's id, name and dates; raises TermNotFound for an unknown id."""
        try:
            term = await self._canvas.get_json(
                f"/api/v1/accounts/{self._account_id}/terms/{term_id}",
            )
        except CanvasApiError as exc:
            if exc.status_code == 404:
                raise TermNotFound(f"Term {term_id} was not found in Canvas.") from exc
            raise
        return {
            "id": term.get("id", term_id),
            "name": term.get("name") or f"Term {term_id}",
            "start_at": term.get("start_at"),
            "end_at": term.get("end_at"),
        }

    async def list_sections(
        self, term_id: int, courses: tuple[str, ...] = COURSE_NUMBERS,
    ) -> list[Section]:
        """
        The term's sections of ``courses`` (THE-101/110/115 by default)
        except GK ones, published or not (one listing call).
        """
        raw = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={"enrollment_term_id": term_id, "search_term": SEARCH_TERM},
        )
        sections = []
        for course in raw:
            number = section_number(course.get("course_code"))
            code = course.get("course_code")
            if number not in courses or course.get("blueprint") or is_gk(code):
                continue
            sections.append(Section(
                course_id=course["id"],
                name=course.get("name") or "",
                course_code=course.get("course_code") or "",
                sis_course_id=course.get("sis_course_id") or "",
                course_number=number,
                published=course.get("workflow_state") == "available",
                campus=campus_of(code),
            ))
        sections.sort(key=lambda s: (s.course_code, s.course_id))
        logger.info("list_sections: %d THE-101/110/115 section(s) in term %s", len(sections), term_id)
        return sections

    async def list_blueprint_candidates(
        self, courses: tuple[str, ...] = COURSE_NUMBERS,
    ) -> list[dict]:
        """Blueprint courses that may be Catechism blueprints for ``courses`` (archived and sandbox ones dropped)."""
        raw = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={"blueprint": "true", "search_term": SEARCH_TERM},
        )
        candidates = []
        for c in raw:
            text = f"{c.get('course_code') or ''} {c.get('name') or ''}"
            if "archived" in text.casefold() or is_sandbox(text):
                continue
            if course_number(text) in courses:
                candidates.append(c)
        return candidates

    async def _exam_quizzes(self, course_id: int) -> list[dict]:
        """The course's quizzes whose titles look like a CCC exam."""
        quizzes = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/quizzes", params={"search_term": EXAM_SEARCH},
        )
        return [q for q in quizzes if exam_number(q.get("title")) is not None]

    async def read_blueprint(self, course: dict) -> BlueprintData | None:
        """
        Read one blueprint's exams, sync state and associations. None when it
        holds no CCC exam (a THE blueprint that isn't a Catechism one), so
        only the exams are read for those. Errors propagate to the caller.
        """
        async with self._semaphore:
            cid = course["id"]
            quizzes = await self._exam_quizzes(cid)
            if not quizzes:
                return None
            template = await self._canvas.get_json(
                f"/api/v1/courses/{cid}/blueprint_templates/default",
            )
            unsynced = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{cid}/blueprint_templates/default/unsynced_changes",
            )
            associated = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{cid}/blueprint_templates/default/associated_courses",
            )
            modules = await self._canvas.get_paginated_json(f"/api/v1/courses/{cid}/modules")
        name = course.get("name") or ""
        code = course.get("course_code") or ""
        return BlueprintData(
            course_id=cid,
            name=name,
            course_code=code,
            course_number=course_number(f"{code} {name}"),
            campus=campus_of(f"{code} {name}"),
            exams=group_exams(quizzes),
            last_sync_at=(template or {}).get("last_export_completed_at"),
            unsynced_changes=len(unsynced or []),
            associated_ids=[a["id"] for a in associated or [] if a.get("id") is not None],
            associated=[
                {"id": a["id"], "course_code": a.get("course_code") or "",
                 "name": a.get("name") or "", "term_name": a.get("term_name") or ""}
                for a in associated or [] if a.get("id") is not None
            ],
            modules=modules or [],
        )

    async def read_section(self, section: Section) -> SectionData:
        """Read one section's exams, modules, Catechism pages and assignment groups."""
        async with self._semaphore:
            cid = section.course_id
            quizzes = await self._exam_quizzes(cid)
            modules = await self._canvas.get_paginated_json(f"/api/v1/courses/{cid}/modules")
            pages = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{cid}/pages", params={"search_term": INFO_PAGE_TITLE},
            )
            groups = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{cid}/assignment_groups", params={"include[]": "assignments"},
            )
        return SectionData(quizzes=quizzes, modules=modules, pages=pages, groups=groups)
