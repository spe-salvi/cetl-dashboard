"""
The Catechism Assessment update: prepare a plan, then apply it.

Prepare (``run_catechism_plan``) is a review of the chosen courses turned
into a plan by the rules in ``planning``; it changes nothing.

Apply (``run_catechism_apply``) carries a prepared plan out, with the
blueprint each section was finally given, in four phases:

1. Blueprints: set the exam dates, lock unlocked exams, move the module.
2. Associations: remove first (a course can belong to one blueprint
   only), then add.
3. Sync every blueprint that got sections, and wait for Canvas to finish.
4. Sections: re-read each one (the sync changes them) and clean it up.

Every Canvas write is recorded as a step with its outcome; one failure
never stops the run, but a blueprint whose dates could not be set or
whose sync failed doesn't have its sections cleaned up.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.catechism_assessment.checks import CAMPUS_MAIN, INFO_PAGE_TITLE, is_catechism_module, placement_move
from tools.catechism_assessment.orchestration import collect_review, requested_courses
from tools.catechism_assessment.planning import (
    blueprint_changes,
    blueprint_label,
    blueprint_options,
    choose_blueprint,
    section_cleanup,
    section_module_move,
    term_season,
)
from tools.catechism_assessment.service import (
    DEFAULT_CONCURRENCY,
    EXAM_SEARCH,
    CatechismService,
    describe_error,
)

logger = logging.getLogger(__name__)

_FAILURES = (CanvasApiError, httpx.TransportError)

SYNC_POLL_SECONDS = 5.0
SYNC_TIMEOUT_SECONDS = 30 * 60
SYNC_DONE = "completed"
SYNC_FAILED = ("exports_failed", "imports_failed")
SYNC_COMMENT = "Catechism Assessment update (CETL dashboard)"

# Sections are cleaned up a few at a time: each is several reads and writes.
CLEANUP_CONCURRENCY = 8


# ---------------------------------------------------------------------------
# Prepare
# ---------------------------------------------------------------------------

async def run_catechism_plan(job: Job, request_data: dict, *, canvas: CanvasClient) -> dict:
    """
    Read the term like a review and work out every change the update would make.

    ``request_data`` is a review request with ``"courses"`` (see
    ``schemas.PlanRequest``). Returns ``{"term", "dates", "courses",
    "blueprints", "sections", "stats", "metrics"}``: each blueprint with
    its ``changes``, each section with its ``choice`` (a blueprint id or
    None), ``options`` and ``note``. Nothing in Canvas changes.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)
    svc = CatechismService(canvas, account_id=settings.canvas_account_id,
                           concurrency=DEFAULT_CONCURRENCY)
    review = await collect_review(job, request_data, svc, desc="Reading")
    term_name = review.term.get("name") or ""
    season = term_season(term_name)

    blueprints = []
    for row in review.blueprint_rows:
        data = review.blueprint_data.get(row["course_id"])
        changes = None
        if data is not None and not row.get("error"):
            changes = blueprint_changes(
                row, expected=review.expected.get(row.get("campus") or CAMPUS_MAIN) or {},
                modules=data.modules, associated=data.associated, term_name=term_name,
            )
        blueprints.append({
            "course_id": row["course_id"],
            "course_code": row["course_code"],
            "name": row["name"],
            "label": blueprint_label(row),
            "course_number": row.get("course_number"),
            "campus": row.get("campus") or CAMPUS_MAIN,
            "url": row["url"],
            "unsynced_changes": row.get("unsynced_changes", 0),
            "changes": changes,
            "error": row.get("error"),
        })

    sections = []
    for row in review.section_rows:
        choice, note = choose_blueprint(row, review.blueprint_rows, season)
        sections.append({
            "course_id": row["course_id"],
            "course_code": row["course_code"],
            "name": row["name"],
            "course_number": row["course_number"],
            "campus": row.get("campus") or CAMPUS_MAIN,
            "published": row.get("published", True),
            "url": row["url"],
            "current_blueprint_id": row.get("blueprint_id"),
            "current_blueprint": row.get("blueprint") or "",
            "choice": choice,
            "note": note,
            "options": blueprint_options(row, review.blueprint_rows),
            "issues": [] if row.get("error") else row.get("issues", []),
            "error": row.get("error"),
        })

    stats = {
        "blueprints": len(blueprints),
        "sections": len(sections),
        "sections_to_choose": sum(1 for s in sections if s["choice"] is None),
        "failed": sum(1 for r in blueprints + sections if r["error"]),
    }
    for key, value in stats.items():
        metrics.record(key, value)
    logger.info("Catechism plan %s for term %s: %s", job.id, review.term.get("id"), stats)
    return {
        "term": review.term,
        "dates": request_data["dates"],
        "courses": list(requested_courses(request_data)),
        "blueprints": blueprints,
        "sections": sections,
        "stats": stats,
        "metrics": metrics.snapshot(),
    }


def resolve_choices(plan: dict, choices: dict[int, int | None]) -> dict[int, int | None]:
    """
    The blueprint each section goes with: the person's choice where given,
    else the plan's. Raises ValueError for a blueprint that isn't one of
    the section's options, or a section that isn't in the plan.
    """
    sections = {s["course_id"]: s for s in plan["sections"]}
    unknown = set(choices) - set(sections)
    if unknown:
        raise ValueError(f"Not in the plan: section(s) {sorted(unknown)}")
    final = {}
    for sid, section in sections.items():
        chosen = choices.get(sid, section["choice"])
        if chosen is not None and chosen not in {o["course_id"] for o in section["options"]}:
            raise ValueError(f"{section['course_code']}: blueprint {chosen} is not one of its options")
        final[sid] = chosen
    return final


# ---------------------------------------------------------------------------
# Canvas writes
# ---------------------------------------------------------------------------

class CatechismWriter:
    """The Canvas writes of the update, each a single call (or a call and a check)."""

    def __init__(self, canvas: CanvasClient, *, poll_seconds: float = SYNC_POLL_SECONDS,
                 timeout_seconds: float = SYNC_TIMEOUT_SECONDS) -> None:
        """Store the client and how often and how long to wait for a sync."""
        self._canvas = canvas
        self._poll = poll_seconds
        self._timeout = timeout_seconds

    async def set_exam_dates(self, course_id: int, quiz_id: int, dates: dict) -> None:
        """Set a quiz's available-from, due and until dates (UTC ISO strings)."""
        await self._canvas.request_json("PUT", f"/api/v1/courses/{course_id}/quizzes/{quiz_id}", data={
            "quiz[unlock_at]": dates["unlock_at"],
            "quiz[due_at]": dates["due_at"],
            "quiz[lock_at]": dates["lock_at"],
            "quiz[notify_of_update]": "false",
        })

    async def lock_quiz(self, blueprint_id: int, quiz_id: int) -> None:
        """Turn the blueprint lock on for a quiz."""
        await self._canvas.request_json(
            "PUT", f"/api/v1/courses/{blueprint_id}/blueprint_templates/default/restrict_item",
            data={"content_type": "quiz", "content_id": quiz_id, "restricted": "true"},
        )

    async def move_module(self, course_id: int, module_id: int, position: int) -> None:
        """Move a module to ``position`` and check it landed right after Week 2."""
        await self._canvas.request_json(
            "PUT", f"/api/v1/courses/{course_id}/modules/{module_id}",
            data={"module[position]": position},
        )
        modules = await self._canvas.get_paginated_json(f"/api/v1/courses/{course_id}/modules")
        module = next((m for m in modules if m.get("id") == module_id), None)
        if module is None or placement_move(modules, module) is not None:
            raise CanvasApiError("Canvas did not put the module right after Week 2; move it by hand")

    async def update_associations(self, blueprint_id: int, *, add: list[int] = (),
                                  remove: list[int] = ()) -> None:
        """Add and/or remove associated courses of a blueprint."""
        data: dict = {}
        if add:
            data["course_ids_to_add[]"] = [str(i) for i in add]
        if remove:
            data["course_ids_to_remove[]"] = [str(i) for i in remove]
        await self._canvas.request_json(
            "PUT", f"/api/v1/courses/{blueprint_id}/blueprint_templates/default/update_associations",
            data=data,
        )

    async def sync(self, blueprint_id: int) -> None:
        """Start a blueprint sync and wait until Canvas reports it finished; raises if it failed."""
        migration = await self._canvas.request_json(
            "POST", f"/api/v1/courses/{blueprint_id}/blueprint_templates/default/migrations",
            data={"comment": SYNC_COMMENT, "send_notification": "false"},
        )
        migration_id = (migration or {}).get("id")
        if migration_id is None:
            raise CanvasApiError("Canvas did not return the sync's id")
        start = time.monotonic()
        while True:
            status = await self._canvas.get_json(
                f"/api/v1/courses/{blueprint_id}/blueprint_templates/default/migrations/{migration_id}",
            )
            state = (status or {}).get("workflow_state")
            if state == SYNC_DONE:
                return
            if state in SYNC_FAILED:
                raise CanvasApiError(f"The sync failed in Canvas ({state})")
            if time.monotonic() - start >= self._timeout:
                raise CanvasApiError(
                    f"The sync had not finished after {self._timeout / 60:.0f} min (still {state!r}); "
                    "check the blueprint's sync history"
                )
            await asyncio.sleep(self._poll)

    async def read_section(self, course_id: int) -> dict:
        """A section's exams, info pages, assignment groups and modules with items, for cleanup."""
        c = self._canvas
        return {
            "quizzes": await c.get_paginated_json(
                f"/api/v1/courses/{course_id}/quizzes", params={"search_term": EXAM_SEARCH}),
            "pages": await c.get_paginated_json(
                f"/api/v1/courses/{course_id}/pages", params={"search_term": INFO_PAGE_TITLE}),
            "groups": await c.get_paginated_json(
                f"/api/v1/courses/{course_id}/assignment_groups", params={"include[]": "assignments"}),
            "modules": await c.get_paginated_json(
                f"/api/v1/courses/{course_id}/modules", params={"include[]": "items"}),
        }

    async def delete(self, course_id: int, action: dict) -> None:
        """Carry out one ``section_cleanup`` deletion."""
        kind = {"delete_quiz": "quizzes", "delete_page": "pages",
                "delete_group": "assignment_groups", "delete_module": "modules"}[action["action"]]
        await self._canvas.request_json("DELETE", f"/api/v1/courses/{course_id}/{kind}/{action['id']}")


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

async def _step(steps: list[dict], label: str, call) -> bool:
    """Run one write, record ``{"label", "ok", "error"}`` and return whether it worked."""
    try:
        await call
    except _FAILURES as exc:
        steps.append({"label": label, "ok": False, "error": describe_error(exc)})
        return False
    steps.append({"label": label, "ok": True, "error": None})
    return True


class _Progress:
    """Counts finished operations across the phases for the progress bar."""

    def __init__(self, job: Job, total: int) -> None:
        """Start at zero of ``total``."""
        self.job, self.total, self.done = job, max(total, 1), 0

    def tick(self, desc: str, count: int = 1) -> None:
        """Mark ``count`` operations done and emit a progress event."""
        self.done = min(self.done + count, self.total)
        self.job.emit("progress", completed=self.done, total=self.total,
                      pct=int(self.done / self.total * 100), desc=desc)


async def run_catechism_apply(
    job: Job, plan: dict, choices: dict[int, int | None], *, canvas: CanvasClient,
    writer: CatechismWriter | None = None,
) -> dict:
    """
    Apply a prepared plan with the final blueprint choices (``resolve_choices``).

    Returns ``{"term", "blueprints", "sections", "stats", "metrics"}``: each
    blueprint and section with the ``steps`` taken and their outcome;
    sections also with ``notes`` for what must be looked at by hand.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)
    writer = writer or CatechismWriter(canvas)
    blueprints = {b["course_id"]: b for b in plan["blueprints"]}
    sections = {s["course_id"]: s for s in plan["sections"]}

    targeted: dict[int, list[int]] = {}
    for sid, bid in choices.items():
        if bid is not None:
            targeted.setdefault(bid, []).append(sid)

    # What moves: removals (from a section's old blueprint, and other terms'
    # courses from a targeted blueprint), then additions.
    removals: dict[int, set[int]] = {}
    additions: dict[int, list[int]] = {}
    for sid, bid in choices.items():
        current = sections[sid]["current_blueprint_id"]
        if bid is None or bid == current:
            continue
        if current is not None:
            removals.setdefault(current, set()).add(sid)
        additions.setdefault(bid, []).append(sid)
    for bid in targeted:
        for course in (blueprints[bid].get("changes") or {}).get("remove_other_terms", []):
            removals.setdefault(bid, set()).add(course["course_id"])

    bp_results = {bid: {"course_id": bid, "label": blueprints[bid]["label"], "url": blueprints[bid]["url"],
                        "steps": [], "synced": False} for bid in targeted}
    sec_results = {sid: {"course_id": sid, "course_code": s["course_code"], "url": s["url"],
                         "campus": s.get("campus") or CAMPUS_MAIN,
                         "blueprint": blueprints[choices[sid]]["label"] if choices.get(sid) else "",
                         "steps": [], "notes": []}
                   for sid, s in sections.items()}
    for sid, bid in choices.items():
        if bid is None:
            sec_results[sid]["notes"].append("No blueprint chosen: skipped")

    total = (sum(len(_blueprint_ops(blueprints[b])) for b in targeted)
             + len(removals) + len(additions) + len(targeted)
             + sum(len(v) for v in targeted.values()))
    progress = _Progress(job, total)
    job.emit("start", message="Updating the blueprints...")

    # --- 1. Blueprints ------------------------------------------------------
    ready: set[int] = set()

    async def update_blueprint(bid: int) -> None:
        """Dates, locks and module placement on one blueprint."""
        steps = bp_results[bid]["steps"]
        ok = True
        for op in _blueprint_ops(blueprints[bid]):
            if op["kind"] == "dates":
                ok &= await _step(steps, f"Exam {op['exam']} dates: {op['from']} → {op['to']}",
                                  writer.set_exam_dates(bid, op["quiz_id"], op["dates"]))
            elif op["kind"] == "lock":
                await _step(steps, f"Lock Exam {op['exam']}", writer.lock_quiz(bid, op["quiz_id"]))
            else:
                await _step(steps, f"Move the Catechism Assessment module after {op['after']}",
                            writer.move_module(bid, op["module_id"], op["position"]))
            progress.tick("Updating blueprints")
        if ok:
            ready.add(bid)

    await asyncio.gather(*(update_blueprint(b) for b in targeted))

    # --- 2. Associations ----------------------------------------------------
    job.emit("progress", completed=progress.done, total=progress.total,
             pct=int(progress.done / progress.total * 100), desc="Updating associations")
    removed_ok: set[int] = set()
    for bid, course_ids in removals.items():
        label = blueprints[bid]["label"] if bid in blueprints else f"Blueprint {bid}"
        steps = bp_results[bid]["steps"] if bid in bp_results else None
        record: list[dict] = steps if steps is not None else []
        if await _step(record, f"Remove {len(course_ids)} course(s) from {label}",
                       writer.update_associations(bid, remove=sorted(course_ids))):
            removed_ok |= course_ids
        for sid in course_ids & set(sections):
            sec_results[sid]["steps"].append({**record[-1], "label": f"Remove from {label}"})
        progress.tick("Updating associations")
    for bid, sids in additions.items():
        addable = [s for s in sids if sections[s]["current_blueprint_id"] is None or s in removed_ok]
        for sid in set(sids) - set(addable):
            sec_results[sid]["steps"].append({"label": f"Add to {blueprints[bid]['label']}", "ok": False,
                                              "error": "Not removed from its old blueprint"})
        if addable:
            # A failed add still lets the sync reach the sections already associated.
            await _step(bp_results[bid]["steps"], f"Add {len(addable)} section(s)",
                        writer.update_associations(bid, add=sorted(addable)))
            for sid in addable:
                sec_results[sid]["steps"].append({**bp_results[bid]["steps"][-1],
                                                  "label": f"Add to {blueprints[bid]['label']}"})
        progress.tick("Updating associations")

    # --- 3. Sync ------------------------------------------------------------
    synced: set[int] = set()

    async def sync_one(bid: int) -> None:
        """Sync one blueprint, unless its dates couldn't be set."""
        if bid not in ready:
            bp_results[bid]["steps"].append({"label": "Sync", "ok": False,
                                             "error": "Skipped: fix the failed steps above, then sync"})
        elif await _step(bp_results[bid]["steps"], "Sync", writer.sync(bid)):
            bp_results[bid]["synced"] = True
            synced.add(bid)
        progress.tick(f"Syncing blueprints ({len(synced)} of {len(targeted)} done)")

    job.emit("progress", completed=progress.done, total=progress.total,
             pct=int(progress.done / progress.total * 100), desc="Syncing blueprints")
    await asyncio.gather(*(sync_one(b) for b in targeted))

    # --- 4. Sections --------------------------------------------------------
    semaphore = asyncio.Semaphore(CLEANUP_CONCURRENCY)

    async def clean_one(sid: int) -> None:
        """Re-read one section after the sync and clean it up."""
        result = sec_results[sid]
        bid = choices[sid]
        async with semaphore:
            if bid not in synced:
                result["notes"].append("Not cleaned up: its blueprint didn't sync")
            else:
                await _clean_section(writer, sid, result)
        progress.tick("Cleaning up sections")

    await asyncio.gather(*(clean_one(s) for s, b in choices.items() if b is not None))

    bp_list = sorted(bp_results.values(), key=lambda b: b["label"])
    sec_list = sorted(sec_results.values(), key=lambda s: (s["course_code"], s["course_id"]))
    stats = {
        "blueprints": len(bp_list),
        "blueprints_synced": len(synced),
        "sections": sum(1 for b in choices.values() if b is not None),
        "steps": sum(len(r["steps"]) for r in bp_list + sec_list),
        "failed_steps": sum(1 for r in bp_list + sec_list for s in r["steps"] if not s["ok"]),
        "sections_to_check": sum(1 for s in sec_list if s["notes"]),
    }
    for key, value in stats.items():
        metrics.record(key, value)
    logger.info("Catechism apply %s: %s", job.id, stats)
    return {"term": plan["term"], "blueprints": bp_list, "sections": sec_list,
            "stats": stats, "metrics": metrics.snapshot()}


def _blueprint_ops(blueprint: dict) -> list[dict]:
    """A blueprint's writes in order: each exam's dates and lock, then the module move."""
    changes = blueprint.get("changes") or {}
    ops = []
    for exam in changes.get("exams", []):
        if exam["set_dates"]:
            ops.append({"kind": "dates", **exam})
        if exam["lock"]:
            ops.append({"kind": "lock", **exam})
    if changes.get("module_move"):
        ops.append({"kind": "move", **changes["module_move"]})
    return ops


async def _clean_section(writer: CatechismWriter, sid: int, result: dict) -> None:
    """Delete the section's duplicates and empty leftovers, then place its module."""
    try:
        data = await writer.read_section(sid)
    except _FAILURES as exc:
        result["notes"].append(f"Could not read the section after the sync: {describe_error(exc)}")
        return
    actions, notes = section_cleanup(**data)
    result["notes"].extend(notes)
    deleted_modules = set()
    for action in actions:
        if await _step(result["steps"], action["label"], writer.delete(sid, action)):
            if action["action"] == "delete_module":
                deleted_modules.add(action["id"])

    modules = [m for m in data["modules"] if m.get("id") not in deleted_modules]
    if not any(is_catechism_module(m) for m in modules):
        return
    move, note = section_module_move(modules)
    if note:
        result["notes"].append(note)
    if move:
        await _step(result["steps"], "Move the Catechism Assessment module right after Week 2",
                    writer.move_module(sid, move["module_id"], move["position"]))
