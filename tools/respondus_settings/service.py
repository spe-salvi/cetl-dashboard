"""
Core service for the Respondus LockDown Browser settings audit.

Per course, this checks three independent things:

1. Is the LockDown Browser tab visible in course navigation?
2. Do practice quizzes exist matching whichever exam-quiz engines
   (classic/new) are actually present? Eight rules, ported verbatim
   from the reference's ``errors.py::page_errors`` — these are
   genuinely course-level booleans, not per-item, and had no bug.
3. Do the six standardized items (download link, intro video, two
   quick-start guides, two practice quizzes) exist, sit in a published
   module, and are they themselves published?

Fixing the aggregation bug
---------------------------
The reference tool's course-level publication check
(``modules_classes.py::get_mod_data``) read a loop variable after the
loop ended to decide the course's overall "is anything unpublished"
verdict — which meant it only ever reflected whichever item happened
to be processed *last*, not all of them. Verified empirically before
this migration: a genuinely unpublished item's problem could be
completely masked by a healthy item processed afterward.

The fix here isn't a patch — it falls out naturally from checking
publication status per item (``_item_publication_errors``) and
collecting the results across every item found, rather than trying to
collapse several items' states into one course-level boolean first.
Same message wording as the original (so historical reports and this
tool's output read the same way); the substance now covers every item.

Fewer Canvas calls
-------------------
The reference issued 10 API calls per course: quizzes were fetched
twice each (once unfiltered in the old ``getters.py`` for the
practice-quiz-presence check, once server-filtered in
``modules_classes.py`` for item matching), and the modules-with-items
endpoint was fetched twice (once for link scanning, once for
module-membership matching). Both were fetched once each here and the
results reused for both purposes — 7 calls per course instead of 10,
a direct consequence of restructuring around one method per course
rather than disjoint thread-global functions.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.respondus_settings.models import (
    RespondusItem,
    STANDARD_ITEM_NAMES,
    apply_module_membership,
    match_classic_quiz,
    match_file,
    match_link,
    match_new_quiz,
    match_page,
    missing_item,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20

# Canvas returns only 10 items per page unless asked; 100 is its maximum.
PER_PAGE = 100


def _title(data: dict) -> str:
    """Return a Canvas object's title as a string, treating a null title as empty."""
    return data.get("title") or ""


@dataclass
class CourseInfo:
    """The few course fields the audit needs, taken from the account course listing."""

    course_id: int
    sis_course_id: str
    course_name: str
    term_id: int


@dataclass
class CourseAuditResult:
    """Everything one course's audit found: rule errors, matched items, and tab state."""

    course: CourseInfo
    errors: list[str] = field(default_factory=list)
    items: list[RespondusItem] = field(default_factory=list)
    tab_visible: bool = False
    error_message: str | None = None  # set only if the course-level fetch itself failed


# ---------------------------------------------------------------------------
# Error rules — ported verbatim from the reference's errors.py
# ---------------------------------------------------------------------------

def _tab_error(tab_visible: bool) -> list[str]:
    """Return the "tab not enabled" error when the LockDown Browser tab is hidden from students."""
    if not tab_visible:
        return ["The LockDown Browser Tab is not Enabled for Students to View!"]
    return []


def _page_errors(has_new_exam: bool, has_classic_exam: bool,
                  has_new_practice: bool, has_classic_practice: bool) -> list[str]:
    """Practice-quiz presence/absence relative to which exam engines exist."""
    errs = []
    if (has_new_practice and has_classic_practice) and not has_new_exam and not has_classic_exam:
        errs.append("Extra New and Classic Practice Quizzes Present!")
    if has_classic_practice and not has_classic_exam:
        errs.append("Extra Classic Practice Quiz Present!")
    if has_new_practice and not has_new_exam:
        errs.append("Extra New Practice Quiz Present!")
    if (has_new_exam and has_classic_exam) and not has_new_practice and not has_classic_practice:
        errs.append("Both New and Classic Practice Quizzes are Missing!")
    if has_classic_exam and not has_classic_practice:
        errs.append("Classic Practice Quiz is Missing!")
    if has_new_exam and not has_new_practice:
        errs.append("New Practice Quiz is Missing!")
    if (has_classic_exam and has_new_practice) and not has_new_exam and not has_classic_practice:
        errs.append("A New Practice Quiz is Present with a Classic Course Exam!")
    if (has_new_exam and has_classic_practice) and not has_classic_exam and not has_new_practice:
        errs.append("A Classic Practice Quiz is Present with a New Course Exam!")
    return errs


def _item_publication_errors(item: RespondusItem) -> list[str]:
    """
    Publication-state checks for one item. Same generic wording as the
    reference's pub_errors — it always said "A Page…" regardless of the
    item's actual type, and that's preserved here for continuity with
    historical reports. `item.exists` is always True for a real
    (non-placeholder) item, so unlike the reference, this never needs to
    special-case "item doesn't exist" — that's handled by simply not
    calling this function for missing items at all.
    """
    errs = []
    if not item.item_pub and not item.mod_pub:
        errs.append("A Page and the Module are not Published!")
    if not item.item_pub:
        errs.append("A Page is not Published!")
    if not item.mod_pub and item.item_pub:
        errs.append("The Module is not Published!")
    if not item.in_mod:
        errs.append("A Page (that exists in the course) is Missing from the Module!")
    return errs


def _describe_error(exc: Exception) -> str:
    """Turn a per-course failure into a short message for the report's "Audit failed" row."""
    if isinstance(exc, CanvasApiError):
        return str(exc) or type(exc).__name__
    detail = str(exc)
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


class RespondusSettingsService:
    """Lists courses and audits each one's Respondus LockDown Browser setup."""

    def __init__(
        self,
        canvas: CanvasClient,
        *,
        account_id: int,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> None:
        """Store the Canvas client and account, and cap concurrent course audits at `concurrency`."""
        self._canvas = canvas
        self._account_id = account_id
        self._semaphore = asyncio.Semaphore(concurrency)

    async def list_courses(self, term_ids: list[int]) -> list[CourseInfo]:
        """Fetch every course in the given terms. One API call per term."""
        courses: list[CourseInfo] = []
        for term_id in term_ids:
            raw = await self._canvas.get_paginated_json(
                f"/api/v1/accounts/{self._account_id}/courses",
                params={"per_page": PER_PAGE, "enrollment_term_id": term_id},
            )
            for data in raw:
                courses.append(CourseInfo(
                    course_id=data["id"],
                    sis_course_id=data.get("sis_course_id") or "N/A",
                    course_name=data.get("name") or "Unknown",
                    term_id=term_id,
                ))
        logger.info("list_courses: %d course(s) across %d term(s)", len(courses), len(term_ids))
        return courses

    async def audit_course(self, course: CourseInfo) -> CourseAuditResult:
        """
        Audit one course, waiting for a free concurrency slot first. Any
        failure (Canvas 4xx/5xx, a network timeout, an unexpected payload)
        is returned as `error_message` instead of raised, so one bad course
        never sinks the whole run.
        """
        async with self._semaphore:
            try:
                return await self._audit_course_inner(course)
            except Exception as exc:  # noqa: BLE001 — per-item isolation, see CONVENTIONS
                logger.warning(
                    "audit_course: course %d failed", course.course_id, exc_info=True,
                )
                return CourseAuditResult(course=course, error_message=_describe_error(exc))

    async def _audit_course_inner(self, course: CourseInfo) -> CourseAuditResult:
        """Fetch one course's tabs, quizzes, pages, files and modules and apply every rule."""
        cid = course.course_id
        page_params = {"per_page": PER_PAGE}
        errors: list[str] = []

        # --- Tab visibility ---
        tabs = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/tabs", params=page_params,
        )
        tab_visible = any(t.get("label") == "LockDown Browser" for t in tabs)
        errors += _tab_error(tab_visible)

        # --- Quizzes: one fetch each, reused for both the exam/practice
        #     presence check and item matching (see module docstring). ---
        classic_quizzes = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/quizzes", params=page_params,
        )
        new_quizzes = await self._canvas.get_paginated_json(
            f"/api/quiz/v1/courses/{cid}/quizzes", params=page_params,
        )

        has_classic_practice = any("Test out" in _title(q) for q in classic_quizzes)
        has_classic_exam = any(
            "Respondus" in _title(q) and "Test out" not in _title(q)
            for q in classic_quizzes
        )
        has_new_practice = any("Test out" in _title(q) for q in new_quizzes)
        has_new_exam = any(
            "Respondus" in _title(q) and "Test out" not in _title(q)
            for q in new_quizzes
        )
        errors += _page_errors(has_new_exam, has_classic_exam, has_new_practice, has_classic_practice)

        # --- Item matching ---
        items: list[RespondusItem] = []

        for q in classic_quizzes:
            item = match_classic_quiz(q)
            if item:
                items.append(item)
        for q in new_quizzes:
            item = match_new_quiz(q)
            if item:
                items.append(item)

        pages = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/pages", params={**page_params, "search_term": "Lockdown"},
        )
        for p in pages:
            item = match_page(p)
            if item:
                items.append(item)

        files_a = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/files", params={**page_params, "search_term": "Quick Start"},
        )
        files_b = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/files", params={**page_params, "search_term": "QuickStart"},
        )
        for f in files_a + files_b:
            item = match_file(f)
            if item:
                items.append(item)

        modules = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{cid}/modules", params={**page_params, "include[]": "items"},
        )
        for module in modules:
            for module_item in module.get("items") or []:
                if module_item.get("type") == "ExternalUrl":
                    item = match_link(module_item)
                    if item:
                        items.append(item)

        # --- Module membership + per-item publication errors ---
        for item in items:
            apply_module_membership(item, modules)
            errors += _item_publication_errors(item)

        # --- Missing standardized items ---
        found_names = {item.item_name for item in items}
        for name in STANDARD_ITEM_NAMES:
            if name not in found_names:
                items.append(missing_item(name))

        return CourseAuditResult(
            course=course,
            errors=sorted(set(errors)),  # dedupe, matching the reference's set()-based dedup
            items=items,
            tab_visible=tab_visible,
        )
