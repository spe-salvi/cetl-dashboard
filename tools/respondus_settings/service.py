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
import re
from dataclasses import dataclass, field

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.respondus_settings.models import (
    ITEM_DOWNLOAD_LINK,
    ITEM_GUIDE_CLASSIC,
    ITEM_GUIDE_NEW,
    ITEM_INTRO_VIDEO,
    ITEM_PRACTICE_CLASSIC_QUIZ,
    ITEM_PRACTICE_NEW_QUIZ,
    RespondusItem,
    STANDARD_ITEM_NAMES,
    apply_module_membership,
    match_file,
    match_link,
    match_page,
    missing_item,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20

# Canvas returns only 10 items per page unless asked; 100 is its maximum.
PER_PAGE = 100

# Online sections carry this in their SIS course id, e.g. 202610-PHL-212-OL-C.
ONLINE_MARKER = "-OL-"

# The `delivery` choices: which sections list_courses keeps.
DELIVERY_ONLINE = "online"
DELIVERY_ON_GROUND = "on_ground"  # every section that isn't online, hybrid included
DELIVERY_ALL = "all"


def _matches_delivery(sis_course_id: str | None, delivery: str) -> bool:
    """
    True if a course with this SIS id belongs to the requested delivery mode.

    A course with no SIS id (a sandbox, a training shell) isn't a real
    section, so it matches no mode, not even "all".
    """
    if not sis_course_id:
        return False
    online = ONLINE_MARKER in sis_course_id
    if delivery == DELIVERY_ONLINE:
        return online
    if delivery == DELIVERY_ON_GROUND:
        return not online
    if delivery == DELIVERY_ALL:
        return True
    raise ValueError(f"unknown delivery mode: {delivery!r}")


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
class CourseSnapshot:
    """The raw Canvas data one course's audit reads (kept for the update's planning)."""

    tabs: list[dict] = field(default_factory=list)
    classic_quizzes: list[dict] = field(default_factory=list)
    new_quizzes: list[dict] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    modules: list[dict] = field(default_factory=list)


@dataclass
class CourseAuditResult:
    """Everything one course's audit found: rule errors, matched items, and tab state."""

    course: CourseInfo
    errors: list[str] = field(default_factory=list)
    items: list[RespondusItem] = field(default_factory=list)
    tab_visible: bool = False
    error_message: str | None = None  # set only if the course-level fetch itself failed
    # Which quiz engines the course's real Respondus exams (and practice quizzes) use.
    has_classic_exam: bool = False
    has_new_exam: bool = False
    has_classic_practice: bool = False
    has_new_practice: bool = False
    snapshot: CourseSnapshot | None = None
    # Practice quizzes known only by sitting in the Respondus module (no
    # "Test out" title), and quizzes counted as exams whose titles look like
    # practice: both for a person to check. Each is (engine, title), engine
    # "classic" or "new".
    renamed_practice: list[tuple[str, str]] = field(default_factory=list)
    practice_lookalikes: list[tuple[str, str]] = field(default_factory=list)

    @property
    def has_exams(self) -> bool:
        """True when the course has at least one real Respondus exam."""
        return self.has_classic_exam or self.has_new_exam


def is_practice_title(title: str) -> bool:
    """A practice ("Test out") quiz title."""
    return "Test out" in title


def is_exam_title(title: str) -> bool:
    """A real Respondus exam title: mentions Respondus and isn't a practice quiz."""
    return "Respondus" in title and not is_practice_title(title)


# An exam title with one of these words may be a renamed practice quiz
# ("PRACTICE RESPONDUS EXAM", "Respondus Sample Test (**Webcam**)").
LOOKALIKE_WORDS = re.compile(r"practice|sample|demo|try out|tryout", re.IGNORECASE)


def is_respondus_module(module: dict) -> bool:
    """A module for the LockDown Browser items: its name mentions Respondus or Lockdown."""
    name = (module.get("name") or "").lower()
    return "respondus" in name or "lockdown" in name


def practice_quizzes(snapshot: CourseSnapshot) -> dict[str, list[tuple[dict, bool]]]:
    """
    Each engine's practice quizzes, as ``(quiz, renamed)``.

    A practice quiz is one titled "Test out…". Instructors sometimes rename
    it, so when an engine has none, that engine's quizzes in the Respondus
    module are taken to be its practice quiz instead (``renamed`` True): a
    guess for a person to check. A "Test out" quiz wins because some
    courses keep a real exam in that module too.
    """
    found: dict[str, list[tuple[dict, bool]]] = {}
    in_module: dict[str, set[str]] = {"classic": set(), "new": set()}
    for module in snapshot.modules:
        if not is_respondus_module(module):
            continue
        for module_item in module.get("items") or []:
            if module_item.get("type") == "Quiz":
                in_module["classic"].add(str(module_item.get("content_id")))
            elif module_item.get("type") == "Assignment":  # a New Quiz is an assignment
                in_module["new"].add(str(module_item.get("content_id")))
    for engine, quizzes in (("classic", snapshot.classic_quizzes), ("new", snapshot.new_quizzes)):
        named = [(q, False) for q in quizzes if is_practice_title(_title(q))]
        found[engine] = named or [(q, True) for q in quizzes if str(q.get("id")) in in_module[engine]]
    return found


def needed_item_names(has_classic_exam: bool, has_new_exam: bool) -> list[str]:
    """
    The standard items a course needs, in module order: none without
    Respondus exams; otherwise the two links, plus the guide and practice
    quiz of each quiz engine its exams use.
    """
    if not (has_classic_exam or has_new_exam):
        return []
    names = [ITEM_DOWNLOAD_LINK, ITEM_INTRO_VIDEO]
    if has_classic_exam:
        names.append(ITEM_GUIDE_CLASSIC)
    if has_new_exam:
        names.append(ITEM_GUIDE_NEW)
    if has_classic_exam:
        names.append(ITEM_PRACTICE_CLASSIC_QUIZ)
    if has_new_exam:
        names.append(ITEM_PRACTICE_NEW_QUIZ)
    return names


def placement_rank(item: RespondusItem) -> tuple[bool, bool, bool, bool]:
    """
    Orders copies of one item from best placed to worst: published in a
    published module first, then in a published module, in any module,
    published. A course often holds a stray second copy of a guide in
    Files; the copy students can reach is the one that counts.
    """
    return (item.in_mod and item.mod_pub and item.item_pub, item.in_mod and item.mod_pub,
            item.in_mod, item.item_pub)


# ---------------------------------------------------------------------------
# Error rules — ported verbatim from the reference's errors.py
# ---------------------------------------------------------------------------

LOCKDOWN_TAB_LABEL = "LockDown Browser"


def _lockdown_tab_visible(tabs: list[dict]) -> bool:
    """
    True if the course's LockDown Browser tab is turned on in Settings > Navigation.

    Canvas lists every tab to an admin token, including turned-off ones, so
    the label alone proves nothing: a turned-off tab is listed with
    ``hidden: true``, and that flag is the on/off switch checked here.

    ``visibility`` is deliberately ignored. Respondus registers its course
    link for instructors, so Canvas reports the LockDown Browser tab as
    ``visibility: "admins"`` whether it is turned on or off (in 2025-27 no
    course had any other value); requiring anything else would fail every
    course.
    """
    return any(
        t.get("label") == LOCKDOWN_TAB_LABEL and not t.get("hidden")
        for t in tabs
    )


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


def describe_error(exc: Exception) -> str:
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

    async def list_courses(
        self, term_ids: list[int], delivery: str = DELIVERY_ONLINE,
    ) -> list[CourseInfo]:
        """
        Fetch the published courses of one delivery mode in the given terms.
        One API call per term.

        Unpublished courses are skipped (``published=true``): a term holds
        hundreds of unused section shells, which students never see.

        ``delivery`` picks the sections: ``"online"`` keeps those whose SIS
        course id contains ``-OL-`` (e.g. ``202610-PHL-212-OL-C``),
        This institution's naming convention for online sections;
        ``"on_ground"`` keeps every other section, hybrid included; ``"all"``
        keeps both. This is matched locally rather than with Canvas's
        ``search_term``, which also matches course names; see
        ``ol_student_activity.service`` for the same choice. Courses with no
        SIS id are skipped in every mode. Fall 2026: 1,299 courses, 874
        published, 222 of those online.
        """
        courses: list[CourseInfo] = []
        for term_id in term_ids:
            raw = await self._canvas.get_paginated_json(
                f"/api/v1/accounts/{self._account_id}/courses",
                params={
                    "per_page": PER_PAGE,
                    "enrollment_term_id": term_id,
                    "published": "true",
                },
            )
            for data in raw:
                if not _matches_delivery(data.get("sis_course_id"), delivery):
                    continue
                courses.append(CourseInfo(
                    course_id=data["id"],
                    sis_course_id=data.get("sis_course_id") or "N/A",
                    course_name=data.get("name") or "Unknown",
                    term_id=term_id,
                ))
        logger.info(
            "list_courses: %d %s course(s) across %d term(s)",
            len(courses), delivery, len(term_ids),
        )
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
                return CourseAuditResult(course=course, error_message=describe_error(exc))

    async def _audit_course_inner(self, course: CourseInfo) -> CourseAuditResult:
        """Fetch one course's tabs, quizzes, pages, files and modules and apply every rule."""
        snapshot = await read_course(self._canvas, course.course_id)
        return evaluate_course(course, snapshot)


async def read_course(canvas: CanvasClient, course_id: int) -> CourseSnapshot:
    """
    Read what the audit needs from one course: 7 GETs, none cached.
    Used by the audit, by Prepare, and by Apply to re-read a course
    just before changing it.
    """
    cid = course_id
    page_params = {"per_page": PER_PAGE}
    tabs = await canvas.get_paginated_json(f"/api/v1/courses/{cid}/tabs", params=page_params)
    # Quizzes: one fetch each, reused for both the exam/practice presence
    # check and item matching (see module docstring).
    classic_quizzes = await canvas.get_paginated_json(
        f"/api/v1/courses/{cid}/quizzes", params=page_params,
    )
    new_quizzes = await canvas.get_paginated_json(
        f"/api/quiz/v1/courses/{cid}/quizzes", params=page_params,
    )
    pages = await canvas.get_paginated_json(
        f"/api/v1/courses/{cid}/pages", params={**page_params, "search_term": "Lockdown"},
    )
    files_a = await canvas.get_paginated_json(
        f"/api/v1/courses/{cid}/files", params={**page_params, "search_term": "Quick Start"},
    )
    files_b = await canvas.get_paginated_json(
        f"/api/v1/courses/{cid}/files", params={**page_params, "search_term": "QuickStart"},
    )
    modules = await canvas.get_paginated_json(
        f"/api/v1/courses/{cid}/modules", params={**page_params, "include[]": "items"},
    )
    return CourseSnapshot(
        tabs=tabs, classic_quizzes=classic_quizzes, new_quizzes=new_quizzes,
        pages=pages, files=files_a + files_b, modules=modules,
    )


def evaluate_course(course: CourseInfo, snapshot: CourseSnapshot) -> CourseAuditResult:
    """Apply every audit rule to one course's data (no Canvas calls)."""
    errors: list[str] = []

    # --- Tab visibility ---
    tab_visible = _lockdown_tab_visible(snapshot.tabs)
    errors += _tab_error(tab_visible)

    # --- Exams and practice quizzes ---
    practice = practice_quizzes(snapshot)
    exams: dict[str, list[dict]] = {}
    for engine, quizzes in (("classic", snapshot.classic_quizzes), ("new", snapshot.new_quizzes)):
        practice_ids = {str(q.get("id")) for q, _ in practice[engine]}
        exams[engine] = [q for q in quizzes
                         if is_exam_title(_title(q)) and str(q.get("id")) not in practice_ids]
    has_classic_exam, has_new_exam = bool(exams["classic"]), bool(exams["new"])
    has_classic_practice, has_new_practice = bool(practice["classic"]), bool(practice["new"])
    errors += _page_errors(has_new_exam, has_classic_exam, has_new_practice, has_classic_practice)

    # --- Item matching ---
    items: list[RespondusItem] = []
    for engine, item_name, item_type in (("classic", ITEM_PRACTICE_CLASSIC_QUIZ, "Classic Quiz"),
                                          ("new", ITEM_PRACTICE_NEW_QUIZ, "New Quiz")):
        for q, _ in practice[engine]:
            items.append(RespondusItem(item_name=item_name, item_type=item_type,
                                       item_id=q.get("id"), item_pub=bool(q.get("published"))))
    for p in snapshot.pages:
        item = match_page(p)
        if item:
            items.append(item)
    seen_files: set = set()
    for f in snapshot.files:
        # A file matching both searches would otherwise be counted twice.
        if f.get("id") is not None and f.get("id") in seen_files:
            continue
        seen_files.add(f.get("id"))
        item = match_file(f)
        if item:
            items.append(item)
    for module in snapshot.modules:
        for module_item in module.get("items") or []:
            if module_item.get("type") == "ExternalUrl":
                item = match_link(module_item)
                if item:
                    items.append(item)

    # --- Module membership + publication errors, for the items the course
    #     needs only (a Classic guide left in Files of a New Quizzes-only
    #     course isn't a problem), each judged on its best-placed copy (a
    #     stray duplicate in Files isn't a problem when another copy is
    #     where students reach it). The update sets up the same items. ---
    for item in items:
        apply_module_membership(item, snapshot.modules)
    copies: dict[str, list[RespondusItem]] = {}
    for item in items:
        copies.setdefault(item.item_name, []).append(item)
    for name in needed_item_names(has_classic_exam, has_new_exam):
        if name in copies:
            errors += _item_publication_errors(max(copies[name], key=placement_rank))

    # --- Missing standardized items ---
    for name in STANDARD_ITEM_NAMES:
        if name not in copies:
            items.append(missing_item(name))

    return CourseAuditResult(
        course=course,
        errors=sorted(set(errors)),  # dedupe, matching the reference's set()-based dedup
        items=items,
        tab_visible=tab_visible,
        has_classic_exam=has_classic_exam,
        has_new_exam=has_new_exam,
        has_classic_practice=has_classic_practice,
        has_new_practice=has_new_practice,
        snapshot=snapshot,
        renamed_practice=[(engine, _title(q)) for engine in ("classic", "new")
                          for q, renamed in practice[engine] if renamed],
        practice_lookalikes=[(engine, _title(q)) for engine in ("classic", "new")
                             for q in exams[engine] if LOOKALIKE_WORDS.search(_title(q))],
    )
