"""
The update's rules: what one course needs to be set up for LockDown Browser.

No Canvas calls here. ``plan_course`` takes a course's audit (with the
raw data it read) and the source course's items, and returns the
changes as a list of actions, in the order Apply carries them out, plus
notes for what is left alone.

Only courses with real Respondus exams are changed. Such a course needs:

- the LockDown Browser tab turned on in Settings > Navigation;
- the Download and Intro Video links;
- for each quiz engine its exams use (Classic, New Quizzes), that
  engine's Quick Start Guide and "Test out" practice quiz;

each published and in a published module. Anything missing is added to
the course's "Respondus Lockdown Browser" module (created after Course
Information when there is none): links with the source's URLs, guides
and practice quizzes copied from the source course. An existing item
that is only in an unpublished module (often an instructor-only one) or
in none is added to that module too; the other module is left alone.

The course keeps only what its exams need: the guide (every copy in
Files) and "Test out" practice quiz of an engine no exam uses are deleted
from the course, after being taken out of every module.

A practice quiz is found by its "Test out" title or, failing that, by
sitting in the Respondus module (``service.practice_quizzes``). One found
the second way is never deleted, and the plan asks a
person to check it (``review``). So does copying in a practice quiz
while a quiz that looks like one (a "Respondus Practice Test") is there:
the course may end up with two.
"""

from __future__ import annotations

from typing import Any

from tools.respondus_settings.models import (
    ITEM_DOWNLOAD_LINK,
    ITEM_GUIDE_CLASSIC,
    ITEM_GUIDE_NEW,
    ITEM_INTRO_VIDEO,
    ITEM_PRACTICE_CLASSIC_QUIZ,
    ITEM_PRACTICE_NEW_QUIZ,
    RespondusItem,
    guide_name,
)
from tools.respondus_settings.service import (
    LOCKDOWN_TAB_LABEL,
    CourseAuditResult,
    is_practice_title,
    is_respondus_module,
    needed_item_names,
    placement_rank,
    practice_quizzes,
)

RESPONDUS_MODULE_NAME = "Respondus Lockdown Browser"

# A new module goes right after the first module whose name contains one of these.
COURSE_INFO_NAMES = ("course information", "start here")

LINK_NAMES = (ITEM_DOWNLOAD_LINK, ITEM_INTRO_VIDEO)
GUIDE_NAMES = (ITEM_GUIDE_CLASSIC, ITEM_GUIDE_NEW)
PRACTICE_NAMES = (ITEM_PRACTICE_CLASSIC_QUIZ, ITEM_PRACTICE_NEW_QUIZ)

# The module-item type Canvas uses for each kind of audited item.
MODULE_ITEM_TYPE = {"Page": "Page", "File": "File", "Classic Quiz": "Quiz", "New Quiz": "Assignment"}


class SourceError(Exception):
    """The source course can't be used: unreadable, or no Respondus module."""


# ---------------------------------------------------------------------------
# The source course
# ---------------------------------------------------------------------------

def _by_position(modules: list[dict]) -> list[dict]:
    """Modules in course order."""
    return sorted(modules, key=lambda m: (m.get("position") or 0))


def source_item_name(module_item: dict) -> str | None:
    """The standard item a module item of the source course stands for, or None."""
    kind = module_item.get("type")
    title = module_item.get("title") or ""
    if kind in ("ExternalUrl", "Page"):
        if "Download" in title:
            return ITEM_DOWNLOAD_LINK
        if "Video" in title:
            return ITEM_INTRO_VIDEO
        return None
    if kind == "File":
        return guide_name(title)
    if kind == "Quiz" and is_practice_title(title):
        return ITEM_PRACTICE_CLASSIC_QUIZ
    if kind == "Assignment" and is_practice_title(title):
        return ITEM_PRACTICE_NEW_QUIZ
    return None


def read_source(course: dict, modules: list[dict]) -> dict:
    """
    The items the update copies, from the source course's Respondus module.

    Returns ``{"course_id", "name", "module", "items", "missing"}``;
    ``items`` maps each standard item name to ``{"type", "title",
    "content_id", "external_url", "new_tab"}``. Raises SourceError when
    the course has no Respondus module.
    """
    module = next((m for m in _by_position(modules) if is_respondus_module(m)), None)
    if module is None:
        raise SourceError(
            f"The source course “{course.get('name') or course.get('id')}” has no "
            f"“{RESPONDUS_MODULE_NAME}” module to copy from."
        )
    items: dict[str, dict] = {}
    for module_item in module.get("items") or []:
        name = source_item_name(module_item)
        if name is None or name in items:
            continue
        items[name] = {
            "type": module_item.get("type"),
            "title": module_item.get("title") or name,
            "content_id": module_item.get("content_id"),
            "external_url": module_item.get("external_url"),
            "new_tab": bool(module_item.get("new_tab", True)),
        }
    order = (*LINK_NAMES, *GUIDE_NAMES, *PRACTICE_NAMES)
    return {
        "course_id": course.get("id"),
        "name": course.get("name") or "",
        "module": module.get("name") or RESPONDUS_MODULE_NAME,
        "items": items,
        "missing": [name for name in order if name not in items],
    }


# ---------------------------------------------------------------------------
# One course
# ---------------------------------------------------------------------------

def needed_items(audit: CourseAuditResult) -> list[str]:
    """The standard items a course needs (see ``service.needed_item_names``)."""
    return needed_item_names(audit.has_classic_exam, audit.has_new_exam)


def holders(item: RespondusItem, modules: list[dict]) -> list[tuple[dict, dict]]:
    """Each module holding the item, with the module item: links by their own id, the rest by type and content id."""
    found = []
    for module in modules:
        for module_item in module.get("items") or []:
            if item.item_type == "Link":
                hit = str(module_item.get("id")) == str(item.item_id)
            else:
                hit = (module_item.get("type") == MODULE_ITEM_TYPE.get(item.item_type)
                       and str(module_item.get("content_id")) == str(item.item_id))
            if hit:
                found.append((module, module_item))
                break
    return found


def new_module_position(modules: list[dict]) -> tuple[int, str | None]:
    """Where a new Respondus module goes: right after Course Information (or Start Here), else at the top."""
    for module in _by_position(modules):
        name = (module.get("name") or "").lower()
        if any(marker in name for marker in COURSE_INFO_NAMES):
            return (module.get("position") or 0) + 1, module.get("name")
    return 1, None


def _item_title(item: RespondusItem, audit: CourseAuditResult, held: list[tuple[dict, dict]]) -> str:
    """The item's own title in Canvas, for labels and new module items."""
    snap = audit.snapshot
    sources = {
        "Page": snap.pages, "File": snap.files,
        "Classic Quiz": snap.classic_quizzes, "New Quiz": snap.new_quizzes,
    }.get(item.item_type, [])
    for data in sources:
        if str(data.get("id")) == str(item.item_id):
            return data.get("title") or data.get("display_name") or item.item_name
    if held:
        return held[0][1].get("title") or item.item_name
    return item.item_name


def _page_url(item: RespondusItem, audit: CourseAuditResult) -> str | None:
    """The page's url slug, which module items and the pages API use."""
    for page in audit.snapshot.pages:
        if str(page.get("id")) == str(item.item_id):
            return page.get("url")
    return None


def _create_action(name: str, source_item: dict, source_name: str) -> dict:
    """Add a missing item: a link with the source's URL, or a copy of the source's guide or quiz."""
    title = source_item["title"]
    if name in LINK_NAMES:
        return {"kind": "add_link", "name": name, "title": title,
                "url": source_item["external_url"], "new_tab": source_item["new_tab"],
                "label": f"Add the link “{title}”"}
    if name in GUIDE_NAMES:
        return {"kind": "copy_file", "name": name, "title": title,
                "source_id": source_item["content_id"],
                "label": f"Copy “{title}” from {source_name}"}
    return {"kind": "copy_quiz", "name": name, "title": title,
            "engine": "classic" if name == ITEM_PRACTICE_CLASSIC_QUIZ else "new",
            "source_id": source_item["content_id"],
            "label": f"Copy the practice quiz “{title}” from {source_name}"}


def _place_action(name: str, item: RespondusItem, title: str, held: list[tuple[dict, dict]],
                  audit: CourseAuditResult, source: dict) -> dict:
    """Put an existing item in the Respondus module."""
    if item.item_type == "Link":
        module_item = held[0][1]
        return {"kind": "add_link", "name": name, "title": title,
                "url": module_item.get("external_url"), "new_tab": bool(module_item.get("new_tab", True)),
                "label": f"Add the link “{title}” (now only in “{held[0][0].get('name')}”)"}
    action = {"kind": "add_item", "name": name, "type": MODULE_ITEM_TYPE[item.item_type], "title": title}
    if item.item_type == "Page":
        action["page_url"] = _page_url(item, audit)
    else:
        action["content_id"] = item.item_id
    if item.item_type == "File":
        # The module title tells students (and the review) which guide it is.
        action["title"] = (source["items"].get(name) or {}).get("title") or name
    where = f"now only in “{held[0][0].get('name')}”, unpublished" if held else "now in no module"
    action["label"] = f"Put “{title}” in the module ({where})"
    return action


def _publish_action(item: RespondusItem, title: str, held: list[tuple[dict, dict]],
                    audit: CourseAuditResult) -> dict:
    """Publish an existing item."""
    action = {"kind": "publish", "item_type": item.item_type, "id": item.item_id,
              "title": title, "label": f"Publish “{title}”"}
    if item.item_type == "Page":
        action["page_url"] = _page_url(item, audit)
    if item.item_type == "Link":
        action["module_id"] = held[0][0].get("id")
    return action


ENGINE_LABEL = {"classic": "Classic", "new": "New Quizzes"}
PRACTICE_NAME = {"classic": ITEM_PRACTICE_CLASSIC_QUIZ, "new": ITEM_PRACTICE_NEW_QUIZ}
GUIDE_ENGINE = {ITEM_GUIDE_CLASSIC: "classic", ITEM_GUIDE_NEW: "new"}


def _uses(audit: CourseAuditResult, engine: str) -> bool:
    """True when the course's exams use this engine."""
    return audit.has_classic_exam if engine == "classic" else audit.has_new_exam


def _file_name(data: dict) -> str:
    """A file's names, for ``guide_name``."""
    return f"{data.get('filename') or ''} {data.get('display_name') or ''}"


def _delete_actions(audit: CourseAuditResult) -> list[dict]:
    """
    Delete an unused engine's guide (every copy in Files) and "Test out"
    practice quiz from the course, taking each out of every module first.

    A file's engine comes from its own name; a module title is used only
    for a guide in the Respondus module that the Files search didn't find.
    A practice quiz known only by sitting in the module is never deleted.
    """
    snap = audit.snapshot
    unused = [engine for engine in ("classic", "new") if not _uses(audit, engine)]
    if not unused:
        return []

    targets: list[tuple[str, str, Any, str]] = []  # (engine, item type, id, title)
    seen: set[str] = set()
    for data in snap.files:
        engine = GUIDE_ENGINE.get(guide_name(_file_name(data)) or "")
        if engine in unused and str(data.get("id")) not in seen:
            seen.add(str(data.get("id")))
            targets.append((engine, "File", data.get("id"), data.get("display_name") or data.get("filename") or ""))
    files_read = {str(f.get("id")) for f in snap.files}
    for module in _by_position(snap.modules):
        if not is_respondus_module(module):
            continue
        for module_item in module.get("items") or []:
            cid = str(module_item.get("content_id"))
            if module_item.get("type") != "File" or cid in files_read or cid in seen:
                continue
            engine = GUIDE_ENGINE.get(guide_name(module_item.get("title") or "") or "")
            if engine in unused:
                seen.add(cid)
                targets.append((engine, "File", module_item.get("content_id"), module_item.get("title") or ""))
    practice = practice_quizzes(snap)
    for engine in unused:
        for quiz, renamed in practice[engine]:
            if not renamed:
                targets.append((engine, "Classic Quiz" if engine == "classic" else "New Quiz", quiz.get("id"),
                                quiz.get("title") or PRACTICE_NAME[engine]))

    actions = []
    for engine, item_type, item_id, title in targets:
        module_type = MODULE_ITEM_TYPE[item_type]
        module_items = [[module.get("id"), module_item.get("id")]
                        for module in snap.modules for module_item in module.get("items") or []
                        if module_item.get("type") == module_type
                        and str(module_item.get("content_id")) == str(item_id)]
        what = "guide" if item_type == "File" else "practice quiz"
        actions.append({"kind": "delete", "item_type": item_type, "id": item_id, "title": title,
                        "module_items": module_items,
                        "label": f"Delete the {ENGINE_LABEL[engine]} {what} “{title}” from the course "
                                 f"(no {ENGINE_LABEL[engine]} exams)"})
    return actions


def _review(audit: CourseAuditResult, item_actions: list[dict]) -> list[str]:
    """What a person should check: practice quizzes guessed from the module, and possible duplicates."""
    review = []
    for engine, title in audit.renamed_practice:
        if _uses(audit, engine):
            review.append(f"“{title}” is taken to be the {ENGINE_LABEL[engine]} practice quiz because it is "
                          f"in the Respondus module: check that it is one (if not, add the practice quiz by hand)")
        else:
            review.append(f"“{title}” is in the Respondus module but the course has no {ENGINE_LABEL[engine]} "
                          f"exams: left as it is, check whether it belongs there")
    copying = {a["engine"] for a in item_actions if a["kind"] == "copy_quiz"}
    for engine, title in audit.practice_lookalikes:
        if engine in copying:
            review.append(f"A {ENGINE_LABEL[engine]} practice quiz is copied in, but “{title}” may already be "
                          f"one: if it is, delete one of the two")
    return review


def plan_course(audit: CourseAuditResult, source: dict) -> dict:
    """
    The changes one course needs, as ``{"actions", "notes", "review"}``.

    Each action is a dict with ``kind`` and ``label`` (a sentence for the
    plan and outcome), in the order Apply makes them: the tab, the module,
    then the items in module order, publishing, and tidying away what the
    course doesn't need. ``notes`` say what is left alone; ``review`` what
    a person should check. A course without Respondus exams needs nothing.
    """
    snap = audit.snapshot
    actions: list[dict] = []
    notes: list[str] = []
    if snap is None or not audit.has_exams:
        return {"actions": actions, "notes": notes, "review": []}

    tab = next((t for t in snap.tabs if t.get("label") == LOCKDOWN_TAB_LABEL), None)
    if tab is None:
        notes.append("The LockDown Browser tool isn't in this course's navigation, so its tab can't be turned on")
    elif tab.get("hidden"):
        actions.append({"kind": "enable_tab", "tab_id": tab.get("id"),
                        "label": "Turn on the LockDown Browser tab"})

    module = next((m for m in _by_position(snap.modules) if is_respondus_module(m)), None)
    uses_module = False
    item_actions: list[dict] = []
    publish_actions: list[dict] = []
    source_name = source.get("name") or "the source course"

    for name in needed_items(audit):
        copies = [i for i in audit.items if i.exists and i.item_name == name]
        if not copies:
            source_item = source["items"].get(name)
            if source_item is None:
                notes.append(f"“{name}” is missing, and the source course has none to copy")
                continue
            item_actions.append(_create_action(name, source_item, source_name))
            uses_module = True
            continue

        best = max(copies, key=placement_rank)
        held = holders(best, snap.modules)
        title = _item_title(best, audit, held)
        placed = any(m.get("published") for m, _ in held)
        replaced_link = False
        if not placed:
            uses_module = True
            in_respondus_module = module is not None and any(m.get("id") == module.get("id") for m, _ in held)
            if not in_respondus_module:
                item_actions.append(_place_action(name, best, title, held, audit, source))
                replaced_link = best.item_type == "Link"
        if not best.item_pub and not replaced_link:
            publish_actions.append(_publish_action(best, title, held, audit))

    if uses_module:
        if module is None:
            position, after = new_module_position(snap.modules)
            where = f"after “{after}”" if after else "at the top of Modules"
            actions.append({"kind": "create_module", "name": RESPONDUS_MODULE_NAME, "position": position,
                            "label": f"Create the “{RESPONDUS_MODULE_NAME}” module {where}"})
            actions.append({"kind": "publish_module", "module_id": None,
                            "label": f"Publish the “{RESPONDUS_MODULE_NAME}” module"})
        elif not module.get("published"):
            actions.append({"kind": "publish_module", "module_id": module.get("id"),
                            "label": f"Publish the “{module.get('name')}” module"})
    actions += item_actions + publish_actions + _delete_actions(audit)
    return {"actions": actions, "notes": notes, "review": _review(audit, item_actions)}
