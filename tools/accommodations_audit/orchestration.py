"""
Top-level orchestration for the accommodations audit.

``run_audit`` is the function submitted to :class:`elearning_shared.jobs.JobRegistry`.
It's the whole pipeline in one place — parse scope, build plans, execute
steps, enrich, filter, collect metrics — using the shared ``CanvasClient``
and ``SqliteCache`` injected from the route layer.

Relationship to the reference project
-------------------------------------
This replaces ``api/jobs.py::run_audit_job`` from the reference project.
The shape is nearly identical; the differences are structural:

- No manual ``job.status`` / ``job.error`` assignment — the shared ``Job``
  handles state transitions inside its ``_run`` wrapper. We return the
  result dict; the wrapper stores it and marks the job succeeded.
- No manual ``asyncio.CancelledError`` sentinel — the shared ``Job.cancel()``
  calls ``task.cancel()`` on the underlying task, which raises
  ``CancelledError`` at the next ``await``. It propagates up naturally.
- No ``httpx.AsyncClient`` construction — the ``CanvasClient`` is passed
  in from the shared connection pool via FastAPI ``Depends()``.
- ``PersistentCache`` and per-run ``RequestCache`` are passed in the same
  way; the persistent one is shared across the process, the request one
  is created per-run inside this function.
- Progress events use ``job.emit(type, **data)`` instead of raw
  ``events.put({...})``. The event shape is preserved.
- Metrics use ``elearning_shared.metrics.RunMetrics`` with registered
  providers (cache, canvas client, request cache). Elapsed durations
  are recorded as counters.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict
from typing import Any

from elearning_shared import demo
from elearning_shared.cache import RequestCache, SqliteCache
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.accommodations_audit.enrichment import Enricher
from tools.accommodations_audit.extensions import extension_rows, needs_sections
from tools.accommodations_audit.split_tests import assigned_only_to, catalog_entry
from tools.accommodations_audit.lti_id_cache import LtiIdCache
from tools.accommodations_audit.lti_participants import DemoParticipantSource, LtiParticipantProvider
from tools.accommodations_audit import report_store
from tools.accommodations_audit.report_scope import (
    MODE_COURSE, MODE_REPORT, MODE_TERM, MODE_USER,
    build_comparison, build_report_plan,
)
from tools.accommodations_audit.resolver import Resolver
from tools.accommodations_audit.planner import (
    AuditPlanner,
    AuditScope,
    StepKind,
    _execute_step,
)
from tools.accommodations_audit.repos.base import AccommodationType
from tools.accommodations_audit.repos.canvas_repo import CanvasRepo
from tools.accommodations_audit.service import AccommodationService

logger = logging.getLogger(__name__)


# Types the CAS comparison can be asked for. Extra attempts are not among
# them: CAS never approves those; they're in the extensions report instead.
_TYPE_MAP = {
    "extra_time":  AccommodationType.EXTRA_TIME,
    "split_test":  AccommodationType.SPLIT_TEST,
    "spell_check": AccommodationType.SPELL_CHECK,
}
# Of those, the ones the service evaluates quiz by quiz. Split test is
# checked from the course quiz lists instead (split_tests.py).
_SERVICE_TYPES = (AccommodationType.EXTRA_TIME, AccommodationType.SPELL_CHECK)
# How many audit steps (roughly: courses) run at once. This is the only
# limit on steps; inside each one the service audits a few quizzes at a
# time (service.QUIZ_CONCURRENCY). New Quiz logins stay one at a time (the
# LTI provider's lock). ACCOMMODATIONS_CONCURRENCY=1 runs one course at a
# time.
DEFAULT_STEP_CONCURRENCY = 5


def _step_concurrency() -> int:
    """Courses audited at once (ACCOMMODATIONS_CONCURRENCY); bad or non-positive values fall back to 5."""
    try:
        value = int(os.environ.get("ACCOMMODATIONS_CONCURRENCY", ""))
    except ValueError:
        return DEFAULT_STEP_CONCURRENCY
    return value if value >= 1 else DEFAULT_STEP_CONCURRENCY


async def _run_bounded(items, work, *, limit, on_done=None) -> list:
    """
    ``await work(item)`` for every item, at most ``limit`` at a time.
    Results come back in input order. ``on_done(item)`` runs as each one
    finishes (for progress events). The first failure cancels the rest and
    is re-raised as itself (not wrapped in an ExceptionGroup), so the job
    reports the same error it would have run one at a time.
    """
    results: list = [None] * len(items)
    semaphore = asyncio.Semaphore(limit)

    async def one(index, item):
        async with semaphore:
            results[index] = await work(item)
        if on_done is not None:
            on_done(item)

    try:
        async with asyncio.TaskGroup() as group:
            for index, item in enumerate(items):
                group.create_task(one(index, item))
    except BaseExceptionGroup as eg:
        raise eg.exceptions[0]
    return results


class _StepProgress:
    """
    Turns step and quiz events into the job's ``progress`` events.

    A step is one course for one engine, and can take minutes (each New
    Quiz may need a browser visit), so progress is reported per quiz too:
    ``pct`` is the sum of every step's fraction done over the step count,
    which moves smoothly even with several courses running at once.
    ``completed`` / ``total`` stay as finished steps out of all steps.
    """

    def __init__(self, job: Job, steps: list, verb: str) -> None:
        """Track ``steps`` for ``job``; ``verb`` starts each message ("Auditing")."""
        self._job = job
        self._total = len(steps)
        self._verb = verb
        self._fraction: dict[int, float] = {}  # id(step) -> 0..1
        self._done = 0

    def on_quiz_for(self, step):
        """An ``on_quiz(done, total, quiz)`` callback for ``audit_course`` on this step."""
        def on_quiz(done: int, total: int, quiz) -> None:
            self._fraction[id(step)] = done / total if total else 0.0
            if total:
                self._emit(f"{self._verb} {_step_label(step)}: quiz {done} of {total}")
        return on_quiz

    def step_done(self, step) -> None:
        """Mark a step finished and report it."""
        self._fraction[id(step)] = 1.0
        self._done += 1
        self._emit(f"{self._verb} {_step_label(step)}: done")

    def _emit(self, desc: str) -> None:
        """Send one progress event."""
        if not self._total:
            return
        pct = min(100, int(sum(self._fraction.values()) / self._total * 100))
        self._job.emit(
            "progress", completed=self._done, total=self._total, pct=pct, desc=desc,
        )


def _step_label(step) -> str:
    """A short name for a step's course and engine, for progress messages."""
    course = step.course
    name = (
        getattr(course, "course_code", None) or getattr(course, "name", None)
        or f"course {step.course_id}"
    )
    engine = "New Quizzes" if step.engine == "new" else "Classic quizzes"
    return f"{name} ({engine})"


def _emit_planning(job: Job) -> None:
    """Tell the page something is happening while courses are looked up."""
    job.emit("progress", completed=0, total=0, pct=0, desc="Finding courses and quizzes…")


_ENGINE_LIST = {
    "all":     ["new", "classic"],
    "new":     ["new"],
    "classic": ["classic"],
}


def _parse_id_or_query(value: str | None) -> tuple[int | None, str | None]:
    """
    Split a scope value into (int_id, query_string).

    Plain integers parse to ``(int, None)``; anything else is a name
    query returning ``(None, str)``. ``None`` in → ``(None, None)``.
    """
    if value is None:
        return None, None
    try:
        return int(value), None
    except (ValueError, TypeError):
        return None, value


def _serialise_row(row) -> dict[str, Any]:
    """Convert an ``AuditRow`` dataclass to a JSON-serialisable dict."""
    return {
        "course_id":           row.course_id,
        "quiz_id":             row.quiz_id,
        "user_id":             row.user_id,
        "item_id":             row.item_id,
        "engine":              row.engine,
        "accommodation_type":  row.accommodation_type.value if row.accommodation_type else None,
        "has_accommodation":   row.has_accommodation,
        "details":             row.details or {},
        "completed":           row.completed,
        "attempts_left":       row.attempts_left,
        "enrollment_term_id":  row.enrollment_term_id,
        "term_name":           row.term_name,
        "course_name":         row.course_name,
        "course_code":         row.course_code,
        "sis_course_id":       row.sis_course_id,
        "quiz_title":          row.quiz_title,
        "quiz_due_at":         row.quiz_due_at,
        "quiz_lock_at":        row.quiz_lock_at,
        "user_name":           row.user_name,
        "sis_user_id":         row.sis_user_id,
    }


def _filter_reportable_rows(rows: list) -> list:
    """
    Remove rows that should not appear in reports.

    1. Test-student rows — user_id is set but sis_user_id is null or the
       string 'None'. Real students always have a SIS user ID at this
       institution; the Canvas test student account does not.
    2. Spell-check rows (user_id=None) are kept — they represent quiz-item
       configuration and are valid audit data.
    """
    def _keep(row) -> bool:
        """True for spell-check rows and for students with a real SIS ID."""
        if row.user_id is None:
            return True  # spell-check row
        sis = row.sis_user_id
        if sis is None or str(sis) == "None" or str(sis).strip() == "":
            return False  # test student
        return True

    before = len(rows)
    filtered = [r for r in rows if _keep(r)]
    dropped = before - len(filtered)
    if dropped:
        logger.debug("_filter_reportable_rows: dropped %d test-student row(s)", dropped)
    return filtered


def _participant_source(canvas, cache):
    """
    Where New Quiz participants (and their extra time) come from: the New
    Quiz LTI service through a browser login, or, in demo mode, the fake
    Canvas (no browser).
    """
    if demo.is_demo():
        return DemoParticipantSource()
    return LtiParticipantProvider(
        http=canvas.http_client,
        canvas_base_url=settings.canvas_base_url,
        lti_id_cache=LtiIdCache(cache),
    )


async def run_audit(
    job: Job,
    request_data: dict[str, Any],
    *,
    canvas: CanvasClient,
    cache: SqliteCache,
) -> dict[str, Any]:
    """Run the audit, then always close the shared LTI browser (if one was opened)."""
    cleanups: list = []
    try:
        return await _run_audit(job, request_data, canvas=canvas, cache=cache, cleanups=cleanups)
    finally:
        for cleanup in cleanups:
            try:
                await cleanup()
            except Exception:
                logger.warning("Audit job %s: cleanup failed", job.id, exc_info=True)


async def _run_audit(
    job: Job,
    request_data: dict[str, Any],
    *,
    canvas: CanvasClient,
    cache: SqliteCache,
    cleanups: list,
) -> dict[str, Any]:
    """
    Execute the full audit pipeline.

    Submitted to ``JobRegistry.submit(tool="accommodations_audit", work=…)``
    with the ``canvas`` and ``cache`` closed over from the route handler.

    Returns
    -------
    dict
        ``{"rows": [row_dict, …], "metrics": <RunMetrics.snapshot()>,
        "warnings": [str, …]}`` -- warnings are non-fatal problems (e.g. a
        New Quiz whose LTI participant data couldn't be read) that would
        otherwise look like "no accommodations found".
        This becomes ``job.result`` and is exposed as the terminal
        ``"result"`` event on the SSE stream, and via ``GET /{id}/rows``.
    """
    metrics = RunMetrics()
    metrics.register_cache(cache, name="persistent_cache")
    metrics.register_canvas_client(canvas)

    # Parse scope
    term_id,   term_query   = _parse_id_or_query(request_data.get("term"))
    course_id, course_query = _parse_id_or_query(request_data.get("course"))
    quiz_id,   quiz_query   = _parse_id_or_query(request_data.get("quiz"))
    user_id,   user_query   = _parse_id_or_query(request_data.get("user"))
    engines = _ENGINE_LIST.get(
        request_data.get("engine", "all"), ["new", "classic"],
    )
    requested_types = [
        _TYPE_MAP[t]
        for t in request_data.get("types", list(_TYPE_MAP.keys()))
        if t in _TYPE_MAP
    ]
    types = [t for t in requested_types if t in _SERVICE_TYPES]
    check_split = AccommodationType.SPLIT_TEST in requested_types

    # Per-run in-memory cache (dedupe repeat lookups within this run)
    request_cache = RequestCache()
    metrics.register(
        "request_cache",
        lambda: {"hits": request_cache.hits, "misses": request_cache.misses},
    )

    # Build the data layer around the injected client + persistent cache
    # New Quizzes keep accommodations only in the New Quiz LTI service, so
    # the "new" engine + extra-time combination needs an LTI participant
    # source. Without one, every new quiz reads as having zero participants.
    needs_lti = "new" in engines and AccommodationType.EXTRA_TIME in types
    participant_source = _participant_source(canvas, cache) if needs_lti else None

    if participant_source is not None:
        cleanups.append(participant_source.close)

    repo = CanvasRepo(
        canvas,
        account_id=settings.canvas_account_id,
        new_quiz_client=participant_source,
        persistent_cache=cache,
    )
    svc = AccommodationService(repo)
    enricher = Enricher(repo=repo)

    audit_start = time.perf_counter()
    _emit_planning(job)

    # How was this audit scoped? (decides how the report is compared, too)
    course_given = course_id is not None or course_query is not None or \
        quiz_id is not None or quiz_query is not None
    if request_data.get("report_scoped"):
        mode = MODE_REPORT
    elif user_id is not None or user_query is not None:
        mode = MODE_USER
    elif course_given:
        mode = MODE_COURSE
    else:
        mode = MODE_TERM

    report = report_store.load_stored()
    # Only the CAS rows for the types this run checks are compared (and, in
    # report mode, only their courses are audited).
    report_records = (
        [r for r in report.records if r.accommodation_type in requested_types]
        if report is not None else []
    )
    report_total = None
    unresolved_keys: list[str] = []

    if mode == MODE_REPORT:
        # Report-scoped: audit exactly the courses the report names, in the
        # term the user chose.
        if report is None:
            raise ValueError("Report-scoped audit requested but no report is stored.")
        if term_id is not None:
            term_ids = [term_id]
        elif term_query is not None:
            term_ids = [t.term_id for t in await Resolver(repo).resolve_term(term_query)]
        else:
            raise ValueError("A term is required to audit against the stored report.")
        report_plan = await build_report_plan(
            repo, term_ids=term_ids, records=report_records,
            engines=engines, types=types,
        )
        all_steps = list(report_plan.steps)
        compare_records = report_plan.records
        report_total = report_plan.total_records
        unresolved_keys = report_plan.unresolved_course_keys
    else:
        # Explicit search: same planning as ever, one plan per engine.
        scopes = [
            AuditScope(
                engine=eng,
                accommodation_types=types,
                term_id=term_id, term_query=term_query,
                course_id=course_id, course_query=course_query,
                quiz_id=quiz_id, quiz_query=quiz_query,
                user_id=user_id, user_query=user_query,
            )
            for eng in engines
        ]
        planner = AuditPlanner(repo)
        plans = await asyncio.gather(*[planner.build(s) for s in scopes])
        all_steps = [step for plan in plans for step in plan.steps]
        compare_records = report_records

    total_steps = len(all_steps)
    job.emit("start", total=total_steps, engines=engines)

    all_rows: list = []
    progress = _StepProgress(job, all_steps, "Auditing")

    async def _audit_step(step) -> list:
        """Rows for one step. With only split test selected there's nothing
        to evaluate per quiz; the steps still say which courses' quiz lists
        to read."""
        if not types:
            return []
        return await _execute_step(step, svc, on_quiz=progress.on_quiz_for(step))

    # Cancellation: shared Job.cancel() -> task.cancel() raises CancelledError
    # here, and the task group cancels every step still running.
    step_results = await _run_bounded(
        all_steps, _audit_step, limit=_step_concurrency(), on_done=progress.step_done,
    )
    for step_rows in step_results:
        all_rows.extend(step_rows)

    quiz_catalog = None
    if check_split:
        job.emit("enrich", message="Looking for split-test quizzes...")
        quiz_catalog = await _build_quiz_catalog(repo, all_steps)

    audit_elapsed = time.perf_counter() - audit_start
    metrics.record("audit_elapsed", round(audit_elapsed, 3))

    job.emit("enrich", message="Enriching display data...")
    enrich_start = time.perf_counter()
    all_rows = await enricher.enrich(all_rows)
    metrics.record("enrich_elapsed", round(time.perf_counter() - enrich_start, 3))

    all_rows = _filter_reportable_rows(all_rows)
    metrics.record("row_count", len(all_rows))

    rows = [_serialise_row(r) for r in all_rows]

    searched_ids: set[str] = set()
    if mode == MODE_USER:
        searched_ids = await _searched_student_sis_ids(repo, all_steps)

    comparison = None
    if report is not None:
        comparison = build_comparison(
            records=compare_records, rows=rows, mode=mode, steps=all_steps,
            course_given=course_given, total_report_rows=report_total,
            unresolved_course_keys=unresolved_keys,
            quiz_catalog=quiz_catalog, searched_student_ids=searched_ids,
        )
        logger.info(
            "Audit job %s compared against stored report: %s", job.id,
            {**comparison["summary"], **comparison["scope"]},
        )

    logger.info(
        "Audit job %s complete: %d rows, %.1fs total",
        job.id, len(rows), metrics.elapsed_seconds(),
    )
    warnings = list(repo.lti_warnings)
    if unresolved_keys:
        shown = ", ".join(unresolved_keys[:15])
        more = f" (+{len(unresolved_keys) - 15} more)" if len(unresolved_keys) > 15 else ""
        warnings.append(
            f"{len(unresolved_keys)} course(s) in the approved-accommodations report "
            f"were not found in Canvas for this term, so they were not audited: "
            f"{shown}{more}."
        )
    for w in warnings:
        logger.warning("Audit job %s: %s", job.id, w)
    return {
        "report_kind": "comparison",
        "rows": rows,
        "metrics": metrics.snapshot(),
        "warnings": warnings,
        "scope_mode": mode,
        "course_given": course_given,
        "types": [t.value for t in requested_types],
        # Kept so a comparison redone later (POST /reconcile) can still check split tests.
        "quiz_catalog": quiz_catalog,
        "searched_student_ids": sorted(searched_ids),
        "reconciliation": comparison,
    }


# ---------------------------------------------------------------------------
# Helpers shared by both reports
# ---------------------------------------------------------------------------

async def _courses_from_steps(repo, steps) -> dict[int, Any]:
    """Each distinct course the steps cover, as a Course (fetched, all at once, if no step has it)."""
    courses: dict[int, Any] = {}
    for step in steps:
        if step.course_id is not None and courses.get(step.course_id) is None:
            courses[step.course_id] = step.course
    missing = [cid for cid, course in courses.items() if course is None]
    if missing and hasattr(repo, "get_course_by_id"):
        fetched = await asyncio.gather(*(repo.get_course_by_id(cid) for cid in missing))
        courses.update(zip(missing, fetched))
    return courses


async def _student_sis_id(repo, user_id: int) -> str | None:
    """A Canvas user's SIS ID (cached profile lookup), or None."""
    user = await repo.get_user(user_id) if hasattr(repo, "get_user") else None
    sis = getattr(user, "sis_user_id", None)
    if sis is None or str(sis).strip() in ("", "None"):
        return None
    return str(sis).strip()


async def _build_quiz_catalog(repo, steps) -> list[dict[str, Any]]:
    """
    Every graded quiz in the audited courses, for split-test matching.

    One Assignments call per course. A quiz assigned to exactly one student
    gets that student's SIS ID, so a split copy titled some other way can
    still be found.
    """
    async def course_entries(item) -> list[dict[str, Any]]:
        """Catalog entries for one course's graded quizzes."""
        course_id, course = item
        quizzes = await repo.list_quiz_assignments(course_id=course_id)
        sis = await _sis_ids_by_user(repo, {uid for q in quizzes for uid in assigned_only_to(q)})
        return [
            catalog_entry(
                quiz, course=course,
                student_only_sis_ids=[s for s in (sis[uid] for uid in assigned_only_to(quiz)) if s],
            )
            for quiz in quizzes
        ]

    courses = list((await _courses_from_steps(repo, steps)).items())
    per_course = await _run_bounded(courses, course_entries, limit=_step_concurrency())
    return [entry for entries in per_course for entry in entries]


async def _searched_student_sis_ids(repo, steps) -> set[str]:
    """SIS IDs of the users a user search resolved to (from its USER steps)."""
    user_ids: set[int] = set()
    for step in steps:
        if step.kind != StepKind.USER:
            continue
        if step.user_id is not None:
            user_ids.add(step.user_id)
        user_ids.update(step.user_ids or ())
    return {s for s in (await _sis_ids_by_user(repo, user_ids)).values() if s}


async def _sis_ids_by_user(repo, user_ids) -> dict[int, str | None]:
    """``_student_sis_id`` for each distinct user, looked up all at once."""
    unique = list(dict.fromkeys(user_ids))
    found = await asyncio.gather(*(_student_sis_id(repo, uid) for uid in unique))
    return dict(zip(unique, found))


# ---------------------------------------------------------------------------
# The stand-alone "Extensions & attempts" report
# ---------------------------------------------------------------------------

async def run_extensions_report(
    job: Job,
    request_data: dict[str, Any],
    *,
    canvas: CanvasClient,
    cache: SqliteCache,
) -> dict[str, Any]:
    """Run the extensions report, then always close the shared LTI browser (if one was opened)."""
    cleanups: list = []
    try:
        return await _run_extensions_report(
            job, request_data, canvas=canvas, cache=cache, cleanups=cleanups,
        )
    finally:
        for cleanup in cleanups:
            try:
                await cleanup()
            except Exception:
                logger.warning("Extensions report %s: cleanup failed", job.id, exc_info=True)


async def _run_extensions_report(
    job: Job,
    request_data: dict[str, Any],
    *,
    canvas: CanvasClient,
    cache: SqliteCache,
    cleanups: list,
) -> dict[str, Any]:
    """
    List every student with a date extension (later than their section's
    or everyone's dates) or additional attempts on a quiz.

    Same scope rules as the audit (term / course / quiz / user, names or
    IDs) but no CAS report. Overrides come from the Assignments API;
    attempts from quiz submissions and, for New Quizzes, from the LTI
    participant data (what the Moderate page sets), which needs the same
    browser login the CAS audit uses for New Quiz extra time.
    """
    metrics = RunMetrics()
    metrics.register_cache(cache, name="persistent_cache")
    metrics.register_canvas_client(canvas)

    term_id,   term_query   = _parse_id_or_query(request_data.get("term"))
    course_id, course_query = _parse_id_or_query(request_data.get("course"))
    quiz_id,   quiz_query   = _parse_id_or_query(request_data.get("quiz"))
    user_id,   user_query   = _parse_id_or_query(request_data.get("user"))
    engines = _ENGINE_LIST.get(request_data.get("engine", "all"), ["new", "classic"])
    attempt_types = [AccommodationType.EXTRA_ATTEMPT]

    participant_source = None
    if "new" in engines:
        participant_source = _participant_source(canvas, cache)
        cleanups.append(participant_source.close)

    repo = CanvasRepo(
        canvas, account_id=settings.canvas_account_id,
        new_quiz_client=participant_source, persistent_cache=cache,
    )
    svc = AccommodationService(repo)
    start = time.perf_counter()
    _emit_planning(job)

    scopes = [
        AuditScope(
            engine=eng, accommodation_types=attempt_types,
            term_id=term_id, term_query=term_query,
            course_id=course_id, course_query=course_query,
            quiz_id=quiz_id, quiz_query=quiz_query,
            user_id=user_id, user_query=user_query,
        )
        for eng in engines
    ]
    planner = AuditPlanner(repo)
    plans = await asyncio.gather(*[planner.build(sc) for sc in scopes])
    steps = [step for plan in plans for step in plan.steps]
    courses = await _courses_from_steps(repo, steps)

    job.emit("start", total=len(steps), engines=engines)
    all_rows: list = []
    progress = _StepProgress(job, steps, "Reading")
    assignments_by_course: dict[int, list] = {}
    # One lock per course, so the classic and new steps for the same course
    # share a single Assignments call even when they run at the same time.
    assignment_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def _course_assignments(course_id: int) -> list:
        """The course's quiz assignments, fetched once per run."""
        async with assignment_locks[course_id]:
            if course_id not in assignments_by_course:
                assignments_by_course[course_id] = await repo.list_quiz_assignments(
                    course_id=course_id,
                )
            return assignments_by_course[course_id]

    sections_by_course: dict[int, dict[int, frozenset[int]]] = {}
    section_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def _student_sections(course_id: int, quizzes: list) -> dict[int, frozenset[int]]:
        """
        Each student's sections, read once per course and only when one of
        its quizzes has dates set per section.
        """
        if not needs_sections(quizzes):
            return {}
        async with section_locks[course_id]:
            if course_id not in sections_by_course:
                sections_by_course[course_id] = await repo.list_student_sections(
                    course_id=course_id,
                )
            return sections_by_course[course_id]

    skipped: list[str] = []

    async def _report_step(step) -> list:
        """
        One step's rows; on a Canvas error, none, with a warning.

        A term-wide report shouldn't die because one course's submissions or
        assignments can't be read, so that course is skipped and named in
        the warnings. Anything that isn't a Canvas error still fails the job.
        """
        try:
            return await _report_step_rows(step)
        except CanvasApiError as exc:
            label = _step_label(step)
            logger.warning("Extensions report %s: skipped %s: %s", job.id, label, exc)
            skipped.append(f"Skipped {label}: Canvas returned an error ({exc}).")
            return []

    async def _report_step_rows(step) -> list:
        """Extra-attempt rows plus date-extension rows for one step."""
        attempt_rows = await _execute_step(step, svc, on_quiz=progress.on_quiz_for(step))
        rows = [r for r in attempt_rows if r.has_accommodation]
        users = None
        if step.kind == StepKind.USER:
            users = step.user_ids if step.user_ids is not None else {step.user_id}
        quizzes = await _course_assignments(step.course_id)
        rows.extend(extension_rows(
            quizzes,
            course=courses.get(step.course_id) or step.course,
            engines=[step.engine],
            quiz_id=step.quiz_id,  # set on QUIZ steps and on user + quiz searches
            user_ids=users,
            sections_by_student=await _student_sections(step.course_id, quizzes),
        ))
        return rows

    for step_rows in await _run_bounded(
        steps, _report_step, limit=_step_concurrency(), on_done=progress.step_done,
    ):
        all_rows.extend(step_rows)

    metrics.record("audit_elapsed", round(time.perf_counter() - start, 3))
    job.emit("enrich", message="Enriching display data...")
    enrich_start = time.perf_counter()
    all_rows = await Enricher(repo=repo).enrich(all_rows)
    metrics.record("enrich_elapsed", round(time.perf_counter() - enrich_start, 3))
    all_rows = _filter_reportable_rows(all_rows)
    all_rows.sort(key=lambda r: (
        r.user_name or "", r.course_name or "", r.quiz_title or "",
        r.accommodation_type.value if r.accommodation_type else "",
    ))
    metrics.record("row_count", len(all_rows))

    logger.info(
        "Extensions report %s complete: %d rows, %.1fs total",
        job.id, len(all_rows), metrics.elapsed_seconds(),
    )
    warnings = list(repo.lti_warnings) + skipped
    for w in warnings:
        logger.warning("Extensions report %s: %s", job.id, w)
    return {
        "report_kind": "extensions",
        "rows": [_serialise_row(r) for r in all_rows],
        "metrics": metrics.snapshot(),
        "warnings": warnings,
        "reconciliation": None,
    }
