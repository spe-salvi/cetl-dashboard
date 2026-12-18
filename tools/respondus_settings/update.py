"""
The Respondus update: prepare a plan, then apply it.

Respondus has no public API, so everything here is on the Canvas side:
the LockDown Browser tab, the "Respondus Lockdown Browser" module, its
links, guides and practice quizzes, and publishing. Whether a quiz
requires LockDown Browser is set in Respondus, not Canvas; a practice
quiz copied in is listed in the outcome to check there.

Prepare (``run_respondus_plan``) reads the courses like an audit and
works out each one's changes with ``planning.plan_course``; it changes
nothing.

Apply (``run_respondus_apply``) re-reads each chosen course just before
changing it (the plan may be up to an hour old) and makes that course's
changes: the tab, the module, copies from the source course, module
items, publishing, then deleting what the course doesn't need. Every Canvas write is a step with its outcome; one
failure never stops the run.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.respondus_settings.config import settings
from tools.respondus_settings.orchestration import audit_courses
from tools.respondus_settings.planning import (
    RESPONDUS_MODULE_NAME,
    SourceError,
    is_respondus_module,
    plan_course,
    read_source,
)
from tools.respondus_settings.service import (
    DEFAULT_CONCURRENCY,
    LOCKDOWN_TAB_LABEL,
    PER_PAGE,
    CourseInfo,
    RespondusSettingsService,
    describe_error,
    evaluate_course,
    is_practice_title,
    read_course,
)

logger = logging.getLogger(__name__)

_FAILURES = (CanvasApiError, httpx.TransportError)

# Courses are changed a few at a time: each is several reads and writes,
# and a practice-quiz copy is a Canvas course copy that takes a while.
APPLY_CONCURRENCY = 6

MIGRATION_DONE = "completed"
MIGRATION_FAILED = ("failed", "pre_process_error")
# A copied New Quiz is an assignment in one of these states until Canvas's
# quiz service has finished copying its content.
NEW_QUIZ_COPYING = ("migrating", "duplicating", "importing")

LDB_NOTE = ("Check in LockDown Browser (the course's tab) that “{title}” requires LockDown Browser: "
            "Canvas can't set that, so a copy may not carry it")


def course_url(canvas: CanvasClient, course_id: int) -> str:
    """The course's home page in Canvas."""
    return f"{canvas.base_url}/courses/{course_id}"


async def load_source(canvas: CanvasClient, course_id: int) -> dict:
    """Read the source course's Respondus module; SourceError if it can't be used."""
    try:
        course = await canvas.get_json(f"/api/v1/courses/{course_id}")
        modules = await canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/modules", params={"per_page": PER_PAGE, "include[]": "items"},
        )
    except _FAILURES as exc:
        raise SourceError(f"Could not read the source course ({course_id}): {describe_error(exc)}") from exc
    source = read_source(course or {"id": course_id}, modules)
    source["url"] = course_url(canvas, course_id)
    return source


def _public_source(source: dict) -> dict:
    """The source course as the plan and outcome show it."""
    return {k: source[k] for k in ("course_id", "name", "url", "module", "missing")}


# ---------------------------------------------------------------------------
# Prepare
# ---------------------------------------------------------------------------

async def run_respondus_plan(job: Job, request_data: dict, *, canvas: CanvasClient) -> dict:
    """
    Read the courses like an audit and work out every change the update would make.

    Returns ``{"terms", "delivery", "source", "courses", "stats", "metrics"}``.
    ``courses`` holds every course with Respondus exams (and any that
    couldn't be read), each with its ``actions``, ``notes`` and current
    audit ``issues``. Nothing in Canvas changes.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)
    job.emit("start", message="Reading the source course...")
    source = await load_source(canvas, settings.respondus_source_course_id)

    svc = RespondusSettingsService(canvas, account_id=settings.canvas_account_id,
                                   concurrency=DEFAULT_CONCURRENCY)
    job.emit("start", message="Fetching courses...")
    courses = await svc.list_courses(request_data["term_ids"], request_data.get("delivery", "online"))
    results = await audit_courses(job, svc, courses, desc="Reading courses") if courses else []

    rows = []
    no_exams = 0
    for result in results:
        course = result.course
        row = {
            "course_id": course.course_id,
            "sis_course_id": course.sis_course_id,
            "course_name": course.course_name,
            "url": course_url(canvas, course.course_id),
            "engines": [],
            "actions": [],
            "notes": [],
            "review": [],
            "issues": [],
            "error": result.error_message,
        }
        if result.error_message is None:
            if not result.has_exams:
                no_exams += 1
                continue
            plan = plan_course(result, source)
            row.update({
                "engines": [e for e, used in (("Classic", result.has_classic_exam),
                                              ("New Quizzes", result.has_new_exam)) if used],
                "actions": plan["actions"],
                "notes": plan["notes"],
                "review": plan["review"],
                "issues": result.errors,
            })
        rows.append(row)
    rows.sort(key=lambda r: (r["course_name"], r["sis_course_id"]))

    stats = {
        "courses": len(results),
        "with_exams": sum(1 for r in rows if r["error"] is None),
        "to_change": sum(1 for r in rows if r["actions"]),
        "changes": sum(len(r["actions"]) for r in rows),
        "no_exams": no_exams,
        "failed": sum(1 for r in rows if r["error"]),
        "to_review": sum(1 for r in rows if r["review"]),
    }
    for key, value in stats.items():
        metrics.record(key, value)
    logger.info("Respondus plan %s: %s", job.id, stats)
    return {
        "terms": request_data["term_ids"],
        "delivery": request_data.get("delivery", "online"),
        "source": _public_source(source),
        "courses": rows,
        "stats": stats,
        "metrics": metrics.snapshot(),
    }


def resolve_courses(plan: dict, skip: list[int]) -> list[int]:
    """
    The courses Apply changes: those in the plan with changes, minus ``skip``.
    Raises ValueError for a skipped id that isn't in the plan.
    """
    in_plan = {c["course_id"] for c in plan["courses"]}
    unknown = set(skip) - in_plan
    if unknown:
        raise ValueError(f"Not in the plan: course(s) {sorted(unknown)}")
    return [c["course_id"] for c in plan["courses"]
            if c["actions"] and not c["error"] and c["course_id"] not in set(skip)]


# ---------------------------------------------------------------------------
# Canvas writes
# ---------------------------------------------------------------------------

class RespondusWriter:
    """The update's Canvas writes, each one call or a call and a wait."""

    def __init__(self, canvas: CanvasClient, *, poll_seconds: float | None = None,
                 timeout_seconds: float | None = None) -> None:
        """Store the client and how often and how long to wait for a practice-quiz copy."""
        self._canvas = canvas
        self._poll = poll_seconds if poll_seconds is not None else settings.copy_poll_seconds
        self._timeout = timeout_seconds if timeout_seconds is not None else settings.copy_timeout_seconds

    async def enable_tab(self, course_id: int, tab_id: str) -> None:
        """Turn a course navigation tab on."""
        await self._canvas.request_json("PUT", f"/api/v1/courses/{course_id}/tabs/{tab_id}",
                                        data={"hidden": "false"})

    async def create_module(self, course_id: int, name: str, position: int) -> int:
        """Create a module at ``position`` and return its id (Canvas creates it unpublished)."""
        module = await self._canvas.request_json("POST", f"/api/v1/courses/{course_id}/modules", data={
            "module[name]": name, "module[position]": str(position),
        })
        module_id = (module or {}).get("id")
        if module_id is None:
            raise CanvasApiError("Canvas did not return the new module's id")
        return module_id

    async def publish_module(self, course_id: int, module_id: int) -> None:
        """Publish a module."""
        await self._canvas.request_json("PUT", f"/api/v1/courses/{course_id}/modules/{module_id}",
                                        data={"module[published]": "true"})

    async def add_link(self, course_id: int, module_id: int, *, title: str, url: str, new_tab: bool) -> None:
        """Add an external-URL item at the end of a module, and publish it."""
        item = await self._canvas.request_json(
            "POST", f"/api/v1/courses/{course_id}/modules/{module_id}/items", data={
                "module_item[type]": "ExternalUrl",
                "module_item[title]": title,
                "module_item[external_url]": url,
                "module_item[new_tab]": "true" if new_tab else "false",
            })
        item_id = (item or {}).get("id")
        if item_id is None:
            raise CanvasApiError("Canvas did not return the new link's id")
        await self.publish_module_item(course_id, module_id, item_id)

    async def add_module_item(self, course_id: int, module_id: int, *, type: str, title: str,
                              content_id=None, page_url: str | None = None) -> None:
        """Add a page, file or quiz at the end of a module."""
        data = {"module_item[type]": type, "module_item[title]": title}
        if page_url:
            data["module_item[page_url]"] = page_url
        else:
            data["module_item[content_id]"] = str(content_id)
        await self._canvas.request_json(
            "POST", f"/api/v1/courses/{course_id}/modules/{module_id}/items", data=data)

    async def publish_module_item(self, course_id: int, module_id: int, item_id) -> None:
        """Publish a module item (for links, the item is all there is to publish)."""
        await self._canvas.request_json(
            "PUT", f"/api/v1/courses/{course_id}/modules/{module_id}/items/{item_id}",
            data={"module_item[published]": "true"})

    async def publish(self, course_id: int, item_type: str, item_id=None, *,
                      page_url: str | None = None, module_id=None) -> None:
        """Publish a page, file (shown to students), Classic quiz, New Quiz or link."""
        c = self._canvas
        if item_type == "Page":
            await c.request_json("PUT", f"/api/v1/courses/{course_id}/pages/{page_url}",
                                 data={"wiki_page[published]": "true"})
        elif item_type == "File":
            await c.request_json("PUT", f"/api/v1/files/{item_id}", data={"locked": "false", "hidden": "false"})
        elif item_type == "Classic Quiz":
            await c.request_json("PUT", f"/api/v1/courses/{course_id}/quizzes/{item_id}",
                                 data={"quiz[published]": "true"})
        elif item_type == "New Quiz":
            await c.request_json("PUT", f"/api/v1/courses/{course_id}/assignments/{item_id}",
                                 data={"assignment[published]": "true"})
        elif item_type == "Link":
            await self.publish_module_item(course_id, module_id, item_id)
        else:
            raise CanvasApiError(f"Don't know how to publish a {item_type!r}")

    async def delete(self, course_id: int, item_type: str, item_id, *, module_items=()) -> None:
        """
        Delete a file, Classic quiz or New Quiz (by its assignment) from the
        course, taking it out of each module in ``module_items``
        (``[module_id, item_id]`` pairs) first. Canvas keeps deleted content
        restorable for a while (the course's /undelete page).
        """
        c = self._canvas
        for module_id, module_item_id in module_items:
            await c.request_json("DELETE", f"/api/v1/courses/{course_id}/modules/{module_id}/items/{module_item_id}")
        if item_type == "File":
            await c.request_json("DELETE", f"/api/v1/files/{item_id}")
        elif item_type == "Classic Quiz":
            await c.request_json("DELETE", f"/api/v1/courses/{course_id}/quizzes/{item_id}")
        elif item_type == "New Quiz":
            await c.request_json("DELETE", f"/api/v1/courses/{course_id}/assignments/{item_id}")
        else:
            raise CanvasApiError(f"Don't know how to delete a {item_type!r}")

    async def copy_file(self, course_id: int, source_file_id: int) -> dict:
        """Copy a file into the course's top Files folder (renamed if the name is taken); return the new file."""
        root = await self._canvas.get_json(f"/api/v1/courses/{course_id}/folders/root")
        new_file = await self._canvas.request_json(
            "POST", f"/api/v1/folders/{root['id']}/copy_file",
            data={"source_file_id": str(source_file_id), "on_duplicate": "rename"},
        )
        if not (new_file or {}).get("id"):
            raise CanvasApiError("Canvas did not return the copied file")
        return new_file

    async def copy_quizzes(self, course_id: int, source_course_id: int, *,
                           quiz_ids: list, assignment_ids: list) -> None:
        """
        Copy Classic quizzes and New Quizzes (by their assignment ids) from
        the source course with a selective course copy, and wait for it.
        """
        data: dict = {
            "migration_type": "course_copy_importer",
            "settings[source_course_id]": str(source_course_id),
        }
        if quiz_ids:
            data["select[quizzes][]"] = [str(i) for i in quiz_ids]
        if assignment_ids:
            data["select[assignments][]"] = [str(i) for i in assignment_ids]
        migration = await self._canvas.request_json(
            "POST", f"/api/v1/courses/{course_id}/content_migrations", data=data)
        migration_id = (migration or {}).get("id")
        if migration_id is None:
            raise CanvasApiError("Canvas did not return the copy's id")
        start = time.monotonic()
        while True:
            status = await self._canvas.get_json(
                f"/api/v1/courses/{course_id}/content_migrations/{migration_id}")
            state = (status or {}).get("workflow_state")
            if state == MIGRATION_DONE:
                return
            if state in MIGRATION_FAILED:
                raise CanvasApiError(f"The copy failed in Canvas ({state}); see the course's Import Content page")
            if time.monotonic() - start >= self._timeout:
                raise CanvasApiError(
                    f"The copy had not finished after {self._timeout / 60:.0f} min (still {state!r}); "
                    "see the course's Import Content page")
            await asyncio.sleep(self._poll)

    async def find_copy(self, course_id: int, *, engine: str, title: str, known_ids: set[str]):
        """The id of the practice quiz the copy made: titled like the source's, and not there before."""
        path = (f"/api/v1/courses/{course_id}/quizzes" if engine == "classic"
                else f"/api/v1/courses/{course_id}/assignments")
        found = await self._canvas.get_paginated_json(path, params={"per_page": PER_PAGE, "search_term": "Test out"})
        fresh = [q for q in found if str(q.get("id")) not in known_ids
                 and is_practice_title(q.get("title") or q.get("name") or "")]
        exact = [q for q in fresh if (q.get("title") or q.get("name")) == title]
        match = (exact or fresh or [None])[0]
        if match is None:
            raise CanvasApiError("The copy finished, but the practice quiz isn't in the course")
        return match["id"]

    async def wait_for_new_quiz(self, course_id: int, assignment_id) -> None:
        """Wait while Canvas's quiz service is still copying a New Quiz's content."""
        start = time.monotonic()
        while True:
            assignment = await self._canvas.get_json(f"/api/v1/courses/{course_id}/assignments/{assignment_id}")
            state = (assignment or {}).get("workflow_state") or ""
            if state.startswith("fail"):
                raise CanvasApiError(f"Canvas could not copy the New Quiz ({state})")
            if state not in NEW_QUIZ_COPYING:
                return
            if time.monotonic() - start >= self._timeout:
                raise CanvasApiError(f"The New Quiz was still copying after {self._timeout / 60:.0f} min")
            await asyncio.sleep(self._poll)


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

async def _step(steps: list[dict], label: str, call):
    """Run one write, record ``{"label", "ok", "error"}``, and return ``(ok, value)``."""
    try:
        value = await call
    except _FAILURES as exc:
        steps.append({"label": label, "ok": False, "error": describe_error(exc)})
        return False, None
    steps.append({"label": label, "ok": True, "error": None})
    return True, value


def _skip(steps: list[dict], label: str, reason: str) -> None:
    """Record a step that wasn't attempted."""
    steps.append({"label": label, "ok": False, "error": f"Skipped: {reason}"})


def _ldb_url(canvas: CanvasClient, course_id: int, tabs: list[dict]) -> str | None:
    """A link to the course's LockDown Browser tab, if Canvas lists one."""
    tab = next((t for t in tabs if t.get("label") == LOCKDOWN_TAB_LABEL), None)
    if tab is None:
        return None
    if tab.get("full_url"):
        return tab["full_url"]
    if tab.get("html_url"):
        return f"{canvas.base_url}{tab['html_url']}"
    return None


async def apply_course(canvas: CanvasClient, writer: RespondusWriter, row: dict, source: dict) -> dict:
    """Re-read one course, work out its changes again, and make them."""
    cid = row["course_id"]
    result = {"course_id": cid, "sis_course_id": row["sis_course_id"], "course_name": row["course_name"],
              "url": row["url"], "ldb_url": None, "steps": [], "notes": [], "review": []}
    steps, notes = result["steps"], result["notes"]
    try:
        snapshot = await read_course(canvas, cid)
    except _FAILURES as exc:
        notes.append(f"Could not read the course: {describe_error(exc)}. Nothing was changed")
        return result
    audit = evaluate_course(CourseInfo(course_id=cid, sis_course_id=row["sis_course_id"],
                                       course_name=row["course_name"], term_id=0), snapshot)
    plan = plan_course(audit, source)
    notes.extend(plan["notes"])
    result["review"] = plan["review"]
    result["ldb_url"] = _ldb_url(canvas, cid, snapshot.tabs)
    actions = plan["actions"]
    if not actions:
        notes.append("Nothing left to change when Apply read the course again")
        return result

    # 1. The tab.
    for action in actions:
        if action["kind"] == "enable_tab":
            await _step(steps, action["label"], writer.enable_tab(cid, action["tab_id"]))

    # 2. The module.
    existing = next((m for m in sorted(snapshot.modules, key=lambda m: m.get("position") or 0)
                     if is_respondus_module(m)), None)
    module_id = existing.get("id") if existing else None
    for action in actions:
        if action["kind"] == "create_module":
            _, module_id = await _step(steps, action["label"],
                                       writer.create_module(cid, action["name"], action["position"]))
        elif action["kind"] == "publish_module":
            if module_id is None:
                _skip(steps, action["label"], "the module couldn't be created")
            else:
                await _step(steps, action["label"], writer.publish_module(cid, module_id))

    # 3. Copies from the source course. `copied` maps an item name to its new
    #    module item (type, content id, title).
    copied: dict[str, dict] = {}
    for action in actions:
        if action["kind"] != "copy_file":
            continue
        ok, new_file = await _step(steps, action["label"], writer.copy_file(cid, action["source_id"]))
        if ok:
            copied[action["name"]] = {"type": "File", "content_id": new_file["id"]}
            if new_file.get("hidden") or new_file.get("locked"):
                await _step(steps, f"Publish “{action['title']}”", writer.publish(cid, "File", new_file["id"]))

    quiz_copies = [a for a in actions if a["kind"] == "copy_quiz"]
    if quiz_copies:
        label = "; ".join(a["label"] for a in quiz_copies)
        ok, _ = await _step(steps, label, writer.copy_quizzes(
            cid, source["course_id"],
            quiz_ids=[a["source_id"] for a in quiz_copies if a["engine"] == "classic"],
            assignment_ids=[a["source_id"] for a in quiz_copies if a["engine"] == "new"],
        ))
        if ok:
            await _settle_quiz_copies(writer, cid, quiz_copies, snapshot, steps, notes, copied)

    # 4. Module items, in module order.
    for action in actions:
        kind = action["kind"]
        if kind not in ("add_link", "add_item", "copy_file", "copy_quiz"):
            continue
        place_label = action["label"] if kind in ("add_link", "add_item") else \
            f"Put “{action['title']}” in the module"
        if kind in ("copy_file", "copy_quiz") and action["name"] not in copied:
            continue  # its copy failed, already recorded
        if module_id is None:
            _skip(steps, place_label, f"there is no “{RESPONDUS_MODULE_NAME}” module")
            continue
        if kind == "add_link":
            await _step(steps, place_label, writer.add_link(
                cid, module_id, title=action["title"], url=action["url"], new_tab=action["new_tab"]))
        elif kind == "add_item":
            await _step(steps, place_label, writer.add_module_item(
                cid, module_id, type=action["type"], title=action["title"],
                content_id=action.get("content_id"), page_url=action.get("page_url")))
        else:
            item = copied[action["name"]]
            await _step(steps, place_label, writer.add_module_item(
                cid, module_id, type=item["type"], title=action["title"], content_id=item["content_id"]))

    # 5. Publishing existing items.
    for action in actions:
        if action["kind"] == "publish":
            await _step(steps, action["label"], writer.publish(
                cid, action["item_type"], action.get("id"),
                page_url=action.get("page_url"), module_id=action.get("module_id")))

    # 6. What the course doesn't need: deleted.
    for action in actions:
        if action["kind"] == "delete":
            await _step(steps, action["label"], writer.delete(
                cid, action["item_type"], action["id"], module_items=action["module_items"]))
    return result


async def _settle_quiz_copies(writer: RespondusWriter, cid: int, quiz_copies: list[dict], snapshot,
                              steps: list[dict], notes: list[str], copied: dict[str, dict]) -> None:
    """Find each copied practice quiz, wait for a New Quiz to finish copying, and publish it."""
    known = {
        "classic": {str(q.get("id")) for q in snapshot.classic_quizzes},
        "new": {str(q.get("id")) for q in snapshot.new_quizzes},
    }
    for action in quiz_copies:
        engine, title = action["engine"], action["title"]
        ok, new_id = await _step(steps, f"Find the copied “{title}”", writer.find_copy(
            cid, engine=engine, title=title, known_ids=known[engine]))
        if not ok:
            continue
        # Tidy the step list: finding the copy isn't a change of its own.
        steps.pop()
        if engine == "new":
            ok, _ = await _step(steps, f"Wait for Canvas to finish copying “{title}”",
                                writer.wait_for_new_quiz(cid, new_id))
            if ok:
                steps.pop()
        copied[action["name"]] = {"type": "Quiz" if engine == "classic" else "Assignment", "content_id": new_id}
        await _step(steps, f"Publish “{title}”",
                    writer.publish(cid, "Classic Quiz" if engine == "classic" else "New Quiz", new_id))
        notes.append(LDB_NOTE.format(title=title))


async def run_respondus_apply(job: Job, plan: dict, course_ids: list[int], *, canvas: CanvasClient,
                              writer: RespondusWriter | None = None) -> dict:
    """
    Apply a prepared plan to ``course_ids`` (``resolve_courses``).

    Returns ``{"source", "courses", "stats", "metrics"}``: each course with
    the ``steps`` taken and their outcome, ``notes`` and ``review`` for
    what to look at by hand, and ``ldb_url``, its LockDown Browser tab.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)
    writer = writer or RespondusWriter(canvas)
    job.emit("start", message="Reading the source course...")
    source = await load_source(canvas, plan["source"]["course_id"])

    rows = {c["course_id"]: c for c in plan["courses"]}
    total = len(course_ids)
    done = 0
    semaphore = asyncio.Semaphore(APPLY_CONCURRENCY)
    job.emit("progress", completed=0, total=total, pct=0, desc="Updating courses")

    async def one(cid: int) -> dict:
        """Update one course, then count it."""
        nonlocal done
        async with semaphore:
            result = await apply_course(canvas, writer, rows[cid], source)
        done += 1
        job.emit("progress", completed=done, total=total,
                 pct=int(done / max(total, 1) * 100), desc="Updating courses")
        return result

    results = await asyncio.gather(*(one(cid) for cid in course_ids))
    results.sort(key=lambda r: (r["course_name"], r["sis_course_id"]))
    stats = {
        "courses": len(results),
        "steps": sum(len(r["steps"]) for r in results),
        "failed_steps": sum(1 for r in results for s in r["steps"] if not s["ok"]),
        "courses_to_check": sum(1 for r in results
                                if r["notes"] or r["review"] or any(not s["ok"] for s in r["steps"])),
    }
    for key, value in stats.items():
        metrics.record(key, value)
    logger.info("Respondus apply %s: %s", job.id, stats)
    return {"source": _public_source(source), "courses": results, "stats": stats,
            "metrics": metrics.snapshot()}
