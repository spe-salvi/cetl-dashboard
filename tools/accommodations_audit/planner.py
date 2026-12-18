"""
Audit planner — resolves input scope into an optimised execution plan.

The planner sits between the CLI and the service layer. It takes a
description of what the user wants to audit (``AuditScope``) and
produces a concrete list of steps (``AuditPlan``) that the service
layer can execute.

Why a planner?
--------------
``AccommodationService`` is the right home for *how* to evaluate
accommodations. The planner owns *what to fetch* and *in what order*.
Separating these concerns:

  - Keeps ``accommodations.py`` focused on evaluation logic.
  - Provides a single place to add new traversal strategies (e.g.
    fuzzy name resolution in Phase 12) without touching the service.
  - Makes traversal independently testable — plan construction is pure
    async logic with no evaluation side effects.

Traversal strategies
--------------------
The planner selects the minimal API traversal for the given scope:

  ┌──────────────────────┬────────────────────────────────────────────┐
  │ Scope                │ Traversal                                  │
  ├──────────────────────┼────────────────────────────────────────────┤
  │ term                 │ list_courses(term) → courses               │
  │ course               │ direct (course_id known)                   │
  │ quiz                 │ direct (course_id + quiz_id known)         │
  │ user                 │ list_enrollments(user) → courses           │
  │ user + term          │ list_enrollments(user, term) → courses     │
  │ user + course        │ direct (no enrollment lookup needed)       │
  │ user + course + quiz │ direct (no enrollment lookup needed)       │
  └──────────────────────┴────────────────────────────────────────────┘

Future traversal strategies (Phase 12):
  - Fuzzy name resolution: resolve term/course/quiz/user names to IDs
    before building the plan, then proceed as above.

Usage
-----
    scope = AuditScope(
        term_id=117,
        engine="classic",
        accommodation_types=[AccommodationType.EXTRA_TIME],
    )
    plan = await AuditPlanner(repo).build(scope)
    rows = await plan.execute(svc, show_progress=True)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field, replace as _dc_replace
from enum import Enum, auto
from typing import TYPE_CHECKING

from tools.accommodations_audit.models.audit import AuditRow
from tools.accommodations_audit.repos.base import AccommodationType
from tools.accommodations_audit.resolver import Resolver

if TYPE_CHECKING:
    from tools.accommodations_audit.repos.base import AccommodationRepo
    from tools.accommodations_audit.service import AccommodationService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AuditScope:
    """
    Describes what the user wants to audit.

    What was typed on the CLI: either a resolved Canvas ID, or (as of
    Phase 12) a name/code query string that the planner resolves into
    one or more IDs before building the plan.

    Parameters
    ----------
    engine:
        One engine string ("new" or "classic"). The CLI passes one
        engine at a time; ``main.py`` calls the planner twice for
        ``--engine all``.
    accommodation_types:
        Types to evaluate. None means all types.
    user_id, term_id, course_id, quiz_id:
        At most one of term_id/course_id/quiz_id should be set when
        user_id is None. When user_id is set, any one scope modifier
        is valid.
    user_query, term_query, course_query, quiz_query:
        Name/code queries for the corresponding entity, used when the
        CLI value didn't parse as a Canvas ID. Ignored once the
        matching *_id field is set — an ID always wins over a query
        for the same entity. ``course_query`` requires a term_id (or
        term_query) in scope; ``quiz_query`` requires a course_id (or
        course_query) in scope.
    """
    engine: str
    accommodation_types: list[AccommodationType] | None = None
    user_id: int | None = None
    user_query: str | None = None
    term_id: int | None = None
    term_query: str | None = None
    course_id: int | None = None
    course_query: str | None = None
    quiz_id: int | None = None
    quiz_query: str | None = None

def _has_queries(scope: AuditScope) -> bool:
    """
    True if *scope* has any name query still awaiting resolution.

    A query field only counts if its corresponding ID field is unset —
    once an ID is known (either typed directly or already resolved),
    the query is redundant and is ignored.
    """
    return (
        (scope.term_query is not None and scope.term_id is None)
        or (scope.course_query is not None and scope.course_id is None)
        or (scope.quiz_query is not None and scope.quiz_id is None)
        or (scope.user_query is not None and scope.user_id is None)
    )

def _replace_scope(scope: AuditScope, **changes) -> AuditScope:
    """Return a new ``AuditScope`` with *changes* applied, leaving *scope* untouched."""
    return _dc_replace(scope, **changes)

# ---------------------------------------------------------------------------
# Plan steps
# ---------------------------------------------------------------------------

class StepKind(Enum):
    """What one AuditStep covers; decides which service method _execute_step calls."""

    TERM   = auto()   # audit all courses in a term
    COURSE = auto()   # audit one course
    QUIZ   = auto()   # audit one quiz
    USER   = auto()   # audit one course filtered to one user

@dataclass(frozen=True)
class AuditStep:
    """
    A single unit of executable audit work.

    The planner produces a list of these; the plan executes them.
    Each step maps to exactly one ``AccommodationService`` method call.
    """
    kind: StepKind
    engine: str
    accommodation_types: list[AccommodationType] | None
    # Populated depending on kind:
    user_id: int | None = None
    term_id: int | None = None
    course_id: int | None = None
    quiz_id: int | None = None
    # Multi-user fan-out (user_query matching >1 user): the set of user
    # ids sharing this course step. Mutually exclusive with user_id —
    # a step has either a single user_id or a user_ids set, not both.
    user_ids: frozenset[int] | None = None
    # Pre-fetched Course object (avoids re-fetch in service layer):
    course: object | None = None  # audit.models.canvas.Course

# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

@dataclass
class AuditPlan:
    """
    A resolved, executable list of audit steps.

    Built by ``AuditPlanner.build()`` and executed by ``execute()``.
    Holds enough context to run the audit without knowing how steps
    were derived — the planner handles derivation, the plan handles
    execution.
    """
    steps: list[AuditStep]
    scope: AuditScope

    @property
    def course_count(self) -> int:
        """Number of distinct course-level steps (for progress bar sizing)."""
        return sum(
            1 for s in self.steps
            if s.kind in (StepKind.COURSE, StepKind.USER)
        )

    async def execute(
        self,
        svc: AccommodationService,
        *,
        semaphore: asyncio.Semaphore,
        show_progress: bool = False,
    ) -> list[AuditRow]:
        """
        Execute all steps concurrently, gated by *semaphore*.

        Each step dispatches to the appropriate service method and
        all results are gathered and flattened into a single list.

        Parameters
        ----------
        svc:
            ``AccommodationService`` instance.
        semaphore:
            Shared semaphore bounding concurrent course-level work.
        show_progress:
            If True, show a tqdm bar advancing as each step completes.
        """
        tasks = [
            _execute_step(step, svc, semaphore=semaphore)
            for step in self.steps
        ]

        if not tasks:
            return []

        desc = _progress_desc(self.scope)

        if show_progress and len(tasks) > 1:
            from tqdm.asyncio import tqdm_asyncio
            results = await tqdm_asyncio.gather(
                *tasks,
                desc=desc,
                unit="course",
                total=len(tasks),
            )
        else:
            results = await asyncio.gather(*tasks)

        return [row for step_rows in results for row in step_rows]

# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------

class AuditPlanner:
    """
    Resolves an ``AuditScope`` into an ``AuditPlan``.

    The planner is stateless between calls — create one instance per
    run and call ``build()`` once per engine (the CLI passes one engine
    at a time).

    Parameters
    ----------
    repo:
        Repository instance. Used to fetch enrollments and course
        objects needed to build the plan. Not used for evaluation.
    """

    def __init__(self, repo: AccommodationRepo) -> None:
        """Store the repo used to resolve scope into a concrete plan."""
        self._repo = repo
        self._resolver = Resolver(repo)

    async def build(self, scope: AuditScope) -> AuditPlan:
        """
        Resolve *scope* into an ``AuditPlan``.

        Performs the minimum API calls needed to determine what work
        to do — name resolution, enrollment lookups, and course
        fetches. No evaluation happens here.

        If *scope* has any unresolved name query (term_query,
        course_query, quiz_query, user_query), it is resolved first —
        see ``_resolve_and_build``. Otherwise the scope is built
        directly from its ID fields.

        Raises
        ------
        NotImplementedError
            If a user-scoped enrollment traversal is requested but the
            repo does not support ``list_enrollments`` (e.g. JsonRepo).
        ValueError
            If the scope is invalid (e.g. quiz_id without course_id
            when user_id is set, or a query is missing required
            context such as course_query without a term).
        audit.resolver.ResolveError
            If a name query matches no Canvas entity.
        """
        if _has_queries(scope):
            return await self._resolve_and_build(scope)
        return await self._build_from_ids(scope)

    async def _resolve_and_build(self, scope: AuditScope) -> AuditPlan:
        """
        Resolve the first unresolved query on *scope* and recurse.

        Resolution order is term → course → quiz → user, since course
        resolution needs a term_id and quiz resolution needs a
        course_id. Each match fans out into its own sub-scope; the
        resulting sub-plans (each built via a recursive ``build()``
        call, so any further queries on that branch are resolved too)
        are merged into one plan.

        A user_query is handled separately: a single match resolves
        and recurses like the others, but multiple matches build a
        deduplicated multi-user plan directly (see
        ``_build_multi_user_plan``) rather than fanning out into N
        independent single-user plans.
        """
        if scope.term_query is not None and scope.term_id is None:
            terms = await self._resolver.resolve_term(scope.term_query)
            plans = await asyncio.gather(*[
                self.build(_replace_scope(scope, term_id=t.term_id, term_query=None))
                for t in terms
            ])
            return _merge_plans(plans, scope)

        if scope.course_query is not None and scope.course_id is None:
            if scope.term_id is None:
                raise ValueError(
                    "course_query requires term_id to be set in the scope."
                )
            courses = await self._resolver.resolve_course(
                scope.course_query, term_id=scope.term_id,
            )
            plans = await asyncio.gather(*[
                self.build(_replace_scope(scope, course_id=c.course_id, course_query=None))
                for c in courses
            ])
            return _merge_plans(plans, scope)

        if scope.quiz_query is not None and scope.quiz_id is None:
            if scope.course_id is None:
                raise ValueError(
                    "quiz_query requires course_id to be set in the scope."
                )
            quizzes = await self._resolver.resolve_quiz(
                scope.quiz_query, course_id=scope.course_id, engine=scope.engine,
            )
            plans = await asyncio.gather(*[
                self.build(_replace_scope(scope, quiz_id=q.quiz_id, quiz_query=None))
                for q in quizzes
            ])
            return _merge_plans(plans, scope)

        if scope.user_query is not None and scope.user_id is None:
            users = await self._resolver.resolve_user(scope.user_query)
            if len(users) == 1:
                return await self.build(
                    _replace_scope(scope, user_id=users[0].id, user_query=None)
                )
            return await self._build_multi_user_plan(scope, users)

        # _has_queries() guarantees one of the branches above is taken.
        raise ValueError("AuditScope has an unresolved query that could not be routed.")

    async def _build_multi_user_plan(self, scope: AuditScope, users: list) -> AuditPlan:
        """
        Build a plan for a user_query matching multiple users.

        Fetches enrollments for every matched user concurrently and
        deduplicates by course: a course shared by several matched
        users gets a single step carrying all of their user ids
        (``AuditStep.user_ids``), rather than one step per user.

        If *scope* already carries a resolved ``course_id`` (a
        ``course_query``/``course_id`` given alongside the user query),
        enrollments are filtered down to that one course. Without this,
        a multi-match user query silently ignores any course constraint
        already present in the scope and audits every course each
        matched user is enrolled in for the term — ``course_id`` would
        be resolved and then thrown away one recursion level later.
        """
        if not hasattr(self._repo, "list_enrollments"):
            raise NotImplementedError(
                "User-scoped auditing with enrollment traversal requires "
                "a CanvasRepo with list_enrollments support. "
                "JsonRepo does not support this."
            )

        user_ids = [u.id for u in users]
        enrollments_by_user = await asyncio.gather(*[
            self._repo.list_enrollments(uid, term_id=scope.term_id)
            for uid in user_ids
        ])

        course_users: dict[int, set[int]] = {}
        for uid, enrollments in zip(user_ids, enrollments_by_user):
            for e in enrollments:
                if scope.course_id is not None and e.course_id != scope.course_id:
                    continue
                course_users.setdefault(e.course_id, set()).add(uid)

        if not course_users:
            logger.info(
                "AuditPlanner: user_query=%r → %d user(s), no active enrollments%s",
                scope.user_query, len(users),
                f" in course {scope.course_id}" if scope.course_id is not None else "",
            )
            return AuditPlan(steps=[], scope=scope)

        course_objects = await asyncio.gather(
            *[self._fetch_course(cid) for cid in course_users],
            return_exceptions=True,
        )
        course_by_id = {
            cid: c
            for cid, c in zip(course_users.keys(), course_objects)
            if not isinstance(c, Exception) and c is not None
        }

        steps = [
            AuditStep(
                kind=StepKind.USER,
                engine=scope.engine,
                accommodation_types=scope.accommodation_types,
                course_id=cid,
                user_ids=frozenset(uids),
                course=course_by_id.get(cid),
                # A quiz given alongside the user search (it needs a course,
                # so every step here is that course) narrows to that quiz.
                quiz_id=scope.quiz_id,
            )
            for cid, uids in course_users.items()
        ]

        logger.info(
            "AuditPlanner: user_query=%r → %d user(s) → %d unique course(s)",
            scope.user_query, len(users), len(steps),
        )
        return AuditPlan(steps=steps, scope=scope)

    async def _build_from_ids(self, scope: AuditScope) -> AuditPlan:
        """
        Resolve an ID-only *scope* (no unresolved queries) into an ``AuditPlan``.

        Raises
        ------
        NotImplementedError
            If a user-scoped enrollment traversal is requested but the
            repo does not support ``list_enrollments`` (e.g. JsonRepo).
        ValueError
            If the scope is invalid (e.g. quiz_id without course_id
            when user_id is set).
        """
        types = scope.accommodation_types

        # --- Quiz scope (most specific, no traversal needed) ---
        if scope.quiz_id is not None:
            if scope.course_id is None:
                raise ValueError(
                    "quiz_id requires course_id to be set in the scope."
                )
            # The course is needed even for one quiz: without it the rows
            # carry no course name, code, SIS ID or term, and the CAS
            # reconciliation (which matches on SIS course ID) would report
            # every approval in the course as missing.
            course = await self._fetch_course(scope.course_id)
            step = AuditStep(
                kind=StepKind.QUIZ if scope.user_id is None else StepKind.USER,
                engine=scope.engine,
                accommodation_types=types,
                user_id=scope.user_id,
                course_id=scope.course_id,
                quiz_id=scope.quiz_id,
                course=course,
            )
            return AuditPlan(steps=[step], scope=scope)

        # --- Course scope (direct, no traversal needed) ---
        if scope.course_id is not None:
            course = await self._fetch_course(scope.course_id)
            step = AuditStep(
                kind=StepKind.USER if scope.user_id is not None else StepKind.COURSE,
                engine=scope.engine,
                accommodation_types=types,
                user_id=scope.user_id,
                course_id=scope.course_id,
                course=course,
            )
            return AuditPlan(steps=[step], scope=scope)

        # --- Term scope (no user — list all courses in term) ---
        if scope.term_id is not None and scope.user_id is None:
            courses = await self._repo.list_courses(
                term_id=scope.term_id, engine=scope.engine,
            )
            steps = [
                AuditStep(
                    kind=StepKind.COURSE,
                    engine=scope.engine,
                    accommodation_types=types,
                    course_id=c.course_id,
                    course=c,
                )
                for c in courses
            ]
            logger.info(
                "AuditPlanner: term=%d → %d course(s) (%s)",
                scope.term_id, len(steps), scope.engine,
            )
            return AuditPlan(steps=steps, scope=scope)

        # --- User scope (enrollment traversal) ---
        if scope.user_id is not None:
            return await self._build_user_plan(scope)

        raise ValueError(
            "AuditScope must specify at least one of: "
            "term_id, course_id, quiz_id, or user_id."
        )

    async def _build_user_plan(self, scope: AuditScope) -> AuditPlan:
        """
        Build a plan for a user-scoped audit by resolving enrollments.

        Fetches the user's active enrollments (optionally filtered by
        term) and produces one COURSE/USER step per enrolled course.
        Also pre-fetches Course objects for each enrollment concurrently
        so the service layer doesn't need to re-fetch them.
        """
        if not hasattr(self._repo, "list_enrollments"):
            raise NotImplementedError(
                "User-scoped auditing with enrollment traversal requires "
                "a CanvasRepo with list_enrollments support. "
                "JsonRepo does not support this."
            )

        enrollments = await self._repo.list_enrollments(
            scope.user_id, term_id=scope.term_id,
        )

        if not enrollments:
            logger.info(
                "AuditPlanner: user_id=%d term_id=%s → no active enrollments",
                scope.user_id, scope.term_id,
            )
            return AuditPlan(steps=[], scope=scope)

        logger.info(
            "AuditPlanner: user_id=%d → %d active enrollment(s)",
            scope.user_id, len(enrollments),
        )

        # Deduplicate course IDs (a user can have multiple enrollment
        # records for the same course, e.g. different sections).
        seen: set[int] = set()
        unique_enrollments = []
        for e in enrollments:
            if e.course_id not in seen:
                seen.add(e.course_id)
                unique_enrollments.append(e)

        if len(unique_enrollments) < len(enrollments):
            logger.debug(
                "AuditPlanner: deduplicated %d → %d unique course(s)",
                len(enrollments), len(unique_enrollments),
            )

        # Pre-fetch Course objects concurrently (usually cache hits).
        course_objects = await asyncio.gather(
            *[self._fetch_course(e.course_id) for e in unique_enrollments],
            return_exceptions=True,
        )
        course_by_id = {
            e.course_id: c
            for e, c in zip(unique_enrollments, course_objects)
            if not isinstance(c, Exception) and c is not None
        }

        steps = [
            AuditStep(
                kind=StepKind.USER,
                engine=scope.engine,
                accommodation_types=scope.accommodation_types,
                user_id=scope.user_id,
                course_id=e.course_id,
                course=course_by_id.get(e.course_id),
            )
            for e in unique_enrollments
        ]

        return AuditPlan(steps=steps, scope=scope)

    async def _fetch_course(self, course_id: int):
        """Fetch a Course object, falling back gracefully on error."""
        if hasattr(self._repo, "get_course_by_id"):
            try:
                return await self._repo.get_course_by_id(course_id)
            except Exception as exc:
                logger.warning(
                    "AuditPlanner: could not fetch course_id=%d: %s",
                    course_id, exc,
                )
        return None

def _merge_plans(plans: list[AuditPlan], scope: AuditScope) -> AuditPlan:
    """Flatten steps from several sub-plans (one per resolved query match) into one plan."""
    steps = [step for plan in plans for step in plan.steps]
    return AuditPlan(steps=steps, scope=scope)

# ---------------------------------------------------------------------------
# Step execution
# ---------------------------------------------------------------------------

async def _execute_step(
    step: AuditStep,
    svc: AccommodationService,
    *,
    semaphore: asyncio.Semaphore | None = None,
    on_quiz=None,
) -> list[AuditRow]:
    """
    Execute a single ``AuditStep`` via the service layer.

    Course-level work is gated by ``semaphore`` when one is given
    (``AuditPlan.execute`` passes one, since it starts every step at
    once). The web jobs leave it out: they already bound how many steps
    run with ``orchestration._run_bounded``. Quiz-level steps are never
    gated. ``on_quiz`` is passed to ``audit_course`` for per-quiz progress.
    """
    types = step.accommodation_types
    gate = semaphore if semaphore is not None else contextlib.nullcontext()

    if step.kind == StepKind.QUIZ:
        return await svc.audit_quiz(
            course_id=step.course_id,
            quiz_id=step.quiz_id,
            engine=step.engine,
            accommodation_types=types,
            _course=step.course,
        )

    if step.kind == StepKind.COURSE:
        async with gate:
            return await svc.audit_course(
                course_id=step.course_id,
                engine=step.engine,
                accommodation_types=types,
                _course=step.course,
                on_quiz=on_quiz,
            )

    if step.kind == StepKind.USER:
        # Single course (or just one quiz in it, when the search named a
        # quiz) filtered to one user, or to a set of users for multi-user
        # query fan-out — gated like a course.
        async with gate:
            if step.quiz_id is not None:
                rows = await svc.audit_quiz(
                    course_id=step.course_id,
                    quiz_id=step.quiz_id,
                    engine=step.engine,
                    accommodation_types=types,
                    _course=step.course,
                )
            else:
                rows = await svc.audit_course(
                    course_id=step.course_id,
                    engine=step.engine,
                    accommodation_types=types,
                    _course=step.course,
                    on_quiz=on_quiz,
                )
            if step.user_ids is not None:
                return _filter_users(rows, step.user_ids)
            return _filter_user(rows, step.user_id)

    if step.kind == StepKind.TERM:
        # TERM steps are expanded into COURSE steps during plan building
        # and should not appear in the final step list. Guard against it.
        logger.warning("AuditPlanner: unexpected TERM step in execute — skipping")
        return []

    return []

def _filter_user(rows: list[AuditRow], user_id: int | None) -> list[AuditRow]:
    """Return only rows belonging to user_id (excludes spell-check rows)."""
    if user_id is None:
        return rows
    return [r for r in rows if r.user_id == user_id]

def _filter_users(rows: list[AuditRow], user_ids: frozenset[int]) -> list[AuditRow]:
    """Return only rows belonging to one of user_ids (multi-user query fan-out)."""
    return [r for r in rows if r.user_id in user_ids]

def _progress_desc(scope: AuditScope) -> str:
    """Build a descriptive label for the tqdm progress bar."""
    if scope.user_id is not None:
        base = f"Auditing courses for user {scope.user_id}"
    elif scope.term_id is not None:
        base = f"Auditing courses (term {scope.term_id})"
    else:
        base = "Auditing"
    return f"{base} ({scope.engine})"
