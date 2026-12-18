"""
The rules of the Catechism Assessment update, with no Canvas calls.

The update does what the Scribe guide does by hand, in this order:

1. On each blueprint that gets sections this term: set both exams' dates
   (Gaming, Austria has its own), lock an exam that was left unlocked, and
   move the Catechism Assessment module right after Week 2 when the
   blueprint has weekly modules.
2. Associations: each section goes with the blueprint chosen for it
   (``choose_blueprint`` picks one; the person can change it), and the
   blueprint's courses from other terms are removed.
3. Sync each of those blueprints.
4. In each section, after the sync: delete exam quizzes and information
   pages that didn't come from the blueprint when the blueprint's copy is
   there, delete empty "Assignments" / "CCC Assessments" groups and empty
   Catechism Assessment modules, and move the module right after Week 2.

These functions only decide; ``update`` carries them out.
"""

from __future__ import annotations

import re

from tools.catechism_assessment.checks import (
    CCC_GROUP,
    DEFAULT_GROUP,
    EXAM_NUMBERS,
    INFO_PAGE_TITLE,
    dates_match,
    describe_dates,
    exam_number,
    is_catechism_module,
    ordered_modules,
    placement_move,
    week_two,
)

# Online sections and blueprints: "THE-110-OL-A", "THE-110-OL Fall BluePrint".
_ONLINE = re.compile(r"-OL(?![A-Z0-9])", re.IGNORECASE)
# The term's season, from its name ("2026-2027 - Fall").
_TERM_SEASON = re.compile(r"\b(Fall|Spring|Summer)\b", re.IGNORECASE)
# A season's online blueprint: "THE-110-OL Fall BluePrint", not "THE-110-OL Fall26 BluePrint".
_SEASON_BLUEPRINT = re.compile(r"\b(Fall|Spring)\s+Blue\s?print\b", re.IGNORECASE)


def is_online(text: str | None) -> bool:
    """True for an online ("-OL") section or blueprint."""
    return bool(_ONLINE.search(text or ""))


def term_season(term_name: str | None) -> str | None:
    """ "fall", "spring" or "summer" from a term name, or None."""
    match = _TERM_SEASON.search(term_name or "")
    return match.group(1).lower() if match else None


def blueprint_season(text: str | None) -> str | None:
    """ "fall" or "spring" for a season's online blueprint ("... Fall BluePrint"), else None."""
    match = _SEASON_BLUEPRINT.search(text or "")
    return match.group(1).lower() if match else None


def blueprint_label(row: dict) -> str:
    """How a blueprint is named in the plan: its course code, or its name."""
    return row.get("course_code") or row.get("name") or f"Course {row.get('course_id')}"


# ---------------------------------------------------------------------------
# Which blueprint a section goes with
# ---------------------------------------------------------------------------

def choose_blueprint(section: dict, blueprints: list[dict], season: str | None) -> tuple[int | None, str]:
    """
    The blueprint a section should be associated with, and a note when the
    person needs to look (empty when the choice is clear).

    ``section`` and ``blueprints`` are review rows. The rule:

    - Same course number and campus (Gaming, Austria with the ``-GA`` ones).
    - An online (``-OL``) section of a course with online blueprints goes
      with the term's season's one ("THE-110-OL Fall BluePrint" in a Fall
      term). Any other section goes with the course's blueprint that isn't
      online (THE-101 and THE-115 online sections share the on-ground one).
    - If the section is already associated with a blueprint that fits these
      rules except for the season (e.g. "THE-110-OL Fall26 BluePrint"), it
      stays there: moving a section to another full-course blueprint copies
      that whole course into it.
    """
    number, campus = section.get("course_number"), section.get("campus") or "main"
    same = [b for b in blueprints if not b.get("error")
            and b.get("course_number") == number and (b.get("campus") or "main") == campus]
    online_section = is_online(section.get("course_code"))
    online_blueprints = [b for b in same if is_online(f"{b.get('course_code')} {b.get('name')}")]

    if online_section and online_blueprints:
        current = section.get("blueprint_id")
        if any(b["course_id"] == current for b in online_blueprints):
            seasonal = [b for b in online_blueprints if blueprint_season(blueprint_label(b))
                        and blueprint_season(blueprint_label(b)) == season]
            if seasonal and seasonal[0]["course_id"] != current:
                return current, (f"Kept on its current blueprint; {blueprint_label(seasonal[0])} "
                                 "would copy its whole course into the section")
            return current, ""
        if season not in ("fall", "spring"):
            return None, "Not a Fall or Spring term: pick the online blueprint"
        matches = [b for b in online_blueprints
                   if blueprint_season(f"{b.get('course_code')} {b.get('name')}") == season]
        if not matches:
            return None, f"No {season.title()} online blueprint found: pick one"
    else:
        matches = [b for b in same if b not in online_blueprints]
        if not matches:
            return None, "No matching blueprint found: pick one"

    if len(matches) > 1:
        current = section.get("blueprint_id")
        if any(b["course_id"] == current for b in matches):
            return current, ""
        return None, "More than one matching blueprint: pick one"
    return matches[0]["course_id"], ""


def blueprint_options(section: dict, blueprints: list[dict]) -> list[dict]:
    """The blueprints a section can be associated with: every readable one for its course number."""
    return [
        {"course_id": b["course_id"], "label": blueprint_label(b), "campus": b.get("campus") or "main"}
        for b in blueprints
        if not b.get("error") and b.get("course_number") == section.get("course_number")
    ]


# ---------------------------------------------------------------------------
# What changes on a blueprint
# ---------------------------------------------------------------------------

def blueprint_changes(row: dict, *, expected: dict[int, dict], modules: list[dict],
                      associated: list[dict], term_name: str) -> dict:
    """
    The plan for one blueprint, used if any section is associated with it.

    ``row`` is its review row; ``expected`` its campus's exam dates;
    ``associated`` its associated courses with their term names. Returns
    ``{"exams": [...], "module_move": {...} | None, "remove_other_terms": [...],
    "notes": [...]}``.
    """
    exams, notes = [], []
    for n in EXAM_NUMBERS:
        exam = row.get(f"exam{n}")
        if exam is None:
            notes.append(f"Exam {n} not found: its dates can't be set")
            continue
        target = expected.get(n)
        change_dates = target is not None and not dates_match(exam, target)
        lock = not exam.get("locked")
        if change_dates or lock:
            exams.append({
                "exam": n,
                "quiz_id": exam["quiz_id"],
                "set_dates": change_dates,
                "from": describe_dates(exam),
                "to": describe_dates(target) if change_dates else "",
                "dates": ({k: target[k] for k in ("unlock_at", "due_at", "lock_at")}
                          if change_dates else None),
                "lock": lock,
            })

    move = None
    ordered = ordered_modules(modules)
    module = next((m for m in ordered if is_catechism_module(m)), None)
    if module is not None:
        position = placement_move(ordered, module)
        if position is not None:
            move = {"module_id": module.get("id"), "position": position,
                    "after": (week_two(ordered).get("name") or "").strip()}

    remove = [
        {"course_id": a["id"], "course_code": a.get("course_code") or "",
         "term_name": a.get("term_name") or ""}
        for a in associated
        if (a.get("term_name") or "") != term_name
    ]
    return {"exams": exams, "module_move": move, "remove_other_terms": remove, "notes": notes}


# ---------------------------------------------------------------------------
# What to clean up in a section after the sync
# ---------------------------------------------------------------------------

def _is_info_page(page: dict) -> bool:
    """True for a "Catechism Assessment Information" page (or a "-2" copy of it)."""
    return (page.get("title") or "").strip().casefold().startswith(INFO_PAGE_TITLE.casefold())


def section_cleanup(*, quizzes: list[dict], pages: list[dict], groups: list[dict],
                    modules: list[dict]) -> tuple[list[dict], list[str]]:
    """
    The deletions to make in a section after the sync, and notes for what
    has to be looked at by hand.

    Only copies that did not come from the blueprint are deleted, and only
    when the blueprint's copy is there. Groups and modules count as empty
    after those deletions. Each action is ``{"action": "delete_quiz" |
    "delete_page" | "delete_group" | "delete_module", "id", "label"}``.

    ``modules`` must include their items (``include[]=items``).
    """
    actions: list[dict] = []
    notes: list[str] = []
    deleted_quizzes: set[int] = set()
    deleted_assignments: set[int] = set()
    deleted_pages: set[str] = set()

    # Exams: keep the blueprint's copy, delete the others.
    for n in EXAM_NUMBERS:
        copies = [q for q in quizzes if exam_number(q.get("title")) == n]
        from_blueprint = [q for q in copies if q.get("is_master_course_child_content")]
        others = [q for q in copies if not q.get("is_master_course_child_content")]
        if not copies:
            notes.append(f"Exam {n} is missing after the sync")
        elif not from_blueprint:
            notes.append(f"Exam {n} has no copy from the blueprint: check it by hand")
        else:
            for quiz in others:
                actions.append({"action": "delete_quiz", "id": quiz["id"],
                                "label": f"Delete duplicate Exam {n} (no lock icon)"})
                deleted_quizzes.add(quiz["id"])
                if quiz.get("assignment_id"):
                    deleted_assignments.add(quiz["assignment_id"])
            if len(from_blueprint) > 1:
                notes.append(f"Exam {n} has {len(from_blueprint)} copies from the blueprint: check by hand")

    # Information pages: keep the blueprint's copy, delete the others.
    info = [p for p in pages if _is_info_page(p)]
    kept = [p for p in info if p.get("is_master_course_child_content")]
    if len(info) > 1:
        if not kept:
            notes.append(f"{len(info)} '{INFO_PAGE_TITLE}' pages, none from the blueprint: check by hand")
        else:
            for page in info:
                if page.get("is_master_course_child_content") or page.get("front_page"):
                    continue
                actions.append({"action": "delete_page", "id": page["url"],
                                "label": f"Delete duplicate page {page.get('title')} ({page['url']})"})
                deleted_pages.add(page["url"])

    # Empty "Assignments" and "CCC Assessments" groups (Canvas needs one group left).
    remaining_groups = len(groups)
    for group in groups:
        name = (group.get("name") or "").strip().casefold()
        if name not in (DEFAULT_GROUP.casefold(), CCC_GROUP.casefold()):
            continue
        left = [a for a in group.get("assignments") or []
                if a.get("id") not in deleted_assignments and a.get("quiz_id") not in deleted_quizzes]
        if not left and remaining_groups > 1:
            actions.append({"action": "delete_group", "id": group["id"],
                            "label": f"Delete empty assignment group '{group.get('name')}'"})
            remaining_groups -= 1

    # Empty Catechism Assessment modules, when one with content stays.
    def items_left(module: dict) -> int:
        """The module's items that survive the deletions above."""
        items = module.get("items")
        if items is None:
            return module.get("items_count") or 0
        return sum(
            1 for i in items
            if not (i.get("type") == "Quiz" and i.get("content_id") in deleted_quizzes)
            and not (i.get("type") == "Page" and i.get("page_url") in deleted_pages)
        )

    named = [m for m in ordered_modules(modules) if is_catechism_module(m)]
    filled = [m for m in named if items_left(m)]
    if not named:
        notes.append("No 'Catechism Assessment' module after the sync")
    elif not filled:
        notes.append("The 'Catechism Assessment' module is empty after the sync: check by hand")
    else:
        for module in named:
            if module not in filled:
                actions.append({"action": "delete_module", "id": module["id"],
                                "label": "Delete empty 'Catechism Assessment' module"})
        if len(filled) > 1:
            notes.append(f"{len(filled)} 'Catechism Assessment' modules have content: check by hand")
    return actions, notes


def section_module_move(modules: list[dict]) -> tuple[dict | None, str | None]:
    """
    The move that puts the section's Catechism module right after Week 2:
    ``{"module_id", "position"}``, or None with a note when it can't be placed
    (no module, or no Week 2 module), or None and no note when it's in place.
    """
    ordered = ordered_modules(modules)
    named = [m for m in ordered if is_catechism_module(m)]
    filled = [m for m in named if m.get("items_count") or m.get("items")]
    module = (filled or named or [None])[0]
    if module is None:
        return None, None  # section_cleanup already notes the missing module
    if week_two(ordered) is None:
        return None, "No Week 2 module: place the 'Catechism Assessment' module by hand"
    position = placement_move(ordered, module)
    if position is None:
        return None, None
    return {"module_id": module["id"], "position": position}, None
