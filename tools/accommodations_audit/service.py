"""
Core business logic for accommodation auditing.

This module contains ``AccommodationService`` — responsible for
*evaluating* accommodations and *building* audit rows. Traversal
concerns (which courses to audit, in what order) have been moved to
``audit.planner`` to keep this module focused.

Responsibilities
----------------
  1. **Context loading** — Fetching and assembling the data needed to
     evaluate accommodations for a quiz (participants, submissions, items).
  2. **Evaluation** — Pure functions that inspect model data and return
     an ``AccommodationResult`` (has/doesn't have + details).
  3. **Audit composition** — ``audit_quiz`` and ``audit_course`` compose
     context loading and evaluation into lists of ``AuditRow`` objects.
     ``audit_term`` and ``audit_user`` are thin wrappers that delegate
     traversal to the planner.

For traversal logic (enrollment resolution, course deduplication,
progress bars), see ``audit.planner``.

Data source routing
-------------------
  +-----------------+---------+--------------------------------------------+
  | Type            | Engine  | Source                                     |
  +-----------------+---------+--------------------------------------------+
  | EXTRA_TIME      | new     | Participant (LTI API — enrollment fields)  |
  | EXTRA_TIME      | classic | Submission (Canvas API — extra_time field) |
  | EXTRA_ATTEMPT   | new     | Participant (LTI) + Submission, larger one |
  | EXTRA_ATTEMPT   | classic | Submission (Canvas API — extra_attempts)   |
  | SPELL_CHECK     | new     | Quiz item (Canvas API — interaction_data)  |
  | SPELL_CHECK     | classic | N/A (classic engine has no per-item config)|
  +-----------------+---------+--------------------------------------------+
"""

import asyncio
import dataclasses
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Iterable

from tools.accommodations_audit.models.audit import AuditRow, AuditRequest
from tools.accommodations_audit.models.canvas import Course, Participant, Quiz, Submission, NewQuizItem
from tools.accommodations_audit.repos.base import AccommodationRepo, AccommodationType

logger = logging.getLogger(__name__)

_DEFAULT_CONCURRENCY = 20
# Quizzes audited at once within one course. Each quiz is a few Canvas
# calls (and, for New Quizzes, LTI calls that queue on one login), so a
# handful overlaps the waiting without piling up requests; the web jobs
# run up to 5 courses at once on top of this.
QUIZ_CONCURRENCY = 4

@dataclass(frozen=True)
class AccommodationResult:
    """The outcome of evaluating a single accommodation for a single user."""
    has_accommodation: bool
    details: dict

@dataclass(frozen=True)
class EvaluationContext:
    """The minimal data slice needed to evaluate one accommodation for one user."""
    engine: str
    participant: Participant | None = None
    submission: Submission | None = None
    items: list[NewQuizItem] | None = None

@dataclass(frozen=True)
class QuizAuditContext:
    """
    Pre-loaded data for auditing all users/items on a single quiz.

    Carries the full Course and Quiz objects so row builders can
    populate human-readable fields without additional API calls.
    """
    course: Course
    quiz: Quiz
    engine: str
    participants: list[Participant]
    submissions: list[Submission]
    items: list[NewQuizItem]
    submissions_by_user: dict[int, Submission]
    submissions_by_session: dict[tuple[str | None, str | None], Submission]

    @property
    def course_id(self) -> int:
        """Shortcut for ``self.course.course_id``."""
        return self.course.course_id

    @property
    def quiz_id(self) -> int:
        """Shortcut for ``self.quiz.quiz_id``."""
        return self.quiz.quiz_id

Evaluator = Callable[[EvaluationContext], AccommodationResult]

class AccommodationService:
    """
    Evaluates accommodations and builds audit rows.

    Parameters
    ----------
    repo:
        Data access layer. Works with both ``CanvasRepo`` and ``JsonRepo``.
    semaphore:
        Shared semaphore passed in from the planner to bound concurrent
        course-level work. When None, a default semaphore is created.
    """

    def __init__(
        self,
        repo: AccommodationRepo,
        *,
        semaphore: asyncio.Semaphore | None = None,
    ):
        """Store the repo, set up the concurrency semaphore, and register the engine/type -> evaluator function lookup table."""
        self.repo = repo
        self._semaphore = semaphore or asyncio.Semaphore(_DEFAULT_CONCURRENCY)
        self._evaluators: dict[tuple[str, AccommodationType], Evaluator] = {
            ("new",     AccommodationType.EXTRA_TIME):    self._evaluate_extra_time_new,
            ("classic", AccommodationType.EXTRA_TIME):    self._evaluate_extra_time_classic,
            ("new",     AccommodationType.EXTRA_ATTEMPT): self._evaluate_extra_attempts,
            ("classic", AccommodationType.EXTRA_ATTEMPT): self._evaluate_extra_attempts,
        }

    # ----------------------------
    # Context builders / loaders
    # ----------------------------

    def _build_evaluation_context(
        self,
        *,
        engine: str,
        participant: Participant | None = None,
        submission: Submission | None = None,
        items: list[NewQuizItem] | None = None,
    ) -> EvaluationContext:
        """Bundle engine + optional participant/submission/items into one EvaluationContext for the evaluator functions."""
        return EvaluationContext(
            engine=engine, participant=participant,
            submission=submission, items=items,
        )

    async def _load_quiz_audit_context(
        self,
        *,
        course: Course,
        quiz: Quiz,
        engine: str,
        accommodation_types: list[AccommodationType] | None = None,
    ) -> QuizAuditContext:
        """
        Eagerly load all data for a quiz into a single context object.

        Accepts pre-fetched Course and Quiz objects so row builders have
        access to human-readable fields without additional API calls.
        """
        course_id = course.course_id
        quiz_id = quiz.quiz_id

        needs_participants = (
            engine == "new"
            and (
                accommodation_types is None
                or AccommodationType.EXTRA_TIME in accommodation_types
                # Attempts granted on a New Quiz's Moderate page live on the
                # participant, not (always) on the Canvas submission.
                or AccommodationType.EXTRA_ATTEMPT in accommodation_types
            )
        )

        submissions = await self.repo.list_submissions(
            course_id=course_id, quiz_id=quiz_id, engine=engine,
        )

        participants: list[Participant] = []
        if needs_participants:
            participants = await self.repo.list_participants(
                course_id=course_id, quiz_id=quiz_id, engine=engine,
            )
            if participants:
                participants = await self._resolve_participant_users(
                    course_id=course_id, quiz_id=quiz_id,
                    participants=participants, submissions=submissions,
                )

        # Questions are only for the spell-check check. Fetching them for
        # anything else wastes a call per quiz, and an error on that call
        # would fail the whole job.
        needs_items = engine == "new" and (
            accommodation_types is None
            or AccommodationType.SPELL_CHECK in accommodation_types
        )
        items: list[NewQuizItem] = []
        if needs_items:
            items = await self.repo.list_items(
                course_id=course_id, quiz_id=quiz_id, engine=engine,
            )

        submissions_by_user = {s.user_id: s for s in submissions}
        submissions_by_session = {
            (s.participant_session_id, s.quiz_session_id): s
            for s in submissions
            if s.participant_session_id is not None or s.quiz_session_id is not None
        }

        return QuizAuditContext(
            course=course, quiz=quiz, engine=engine,
            participants=participants, submissions=submissions, items=items,
            submissions_by_user=submissions_by_user,
            submissions_by_session=submissions_by_session,
        )

    async def _resolve_participant_users(
        self,
        *,
        course_id: int,
        quiz_id: int,
        participants: list[Participant],
        submissions: list[Submission],
    ) -> list[Participant]:
        """
        Replace each participant's New Quiz user number with its Canvas user ID.

        The New Quiz service numbers users its own way, so its ``user_id`` is
        never the Canvas one. In order:

        1. Session: the Canvas submission's external_tool_url names the
           participant session -- exact, but only once the student has
           opened the quiz. It names the latest session, so every one of
           the participant's sessions (one per attempt) is tried.
        2. Name: the participant's ``full_name`` against the course roster,
           only when exactly one student (not already matched) has it --
           covers students given time or attempts before starting.

        Participants matched neither way are dropped rather than reported
        against the wrong person. There is a warning when some
        participants matched and others didn't, and always when one that
        is dropped has extra time or attempts, since those would otherwise
        vanish without a message.
        """
        canvas_by_session = {
            s.participant_session_id: s.user_id
            for s in submissions
            if _has_value(s.participant_session_id)
        }
        roster_lookup = getattr(self.repo, "list_course_students", None)
        roster = (await roster_lookup(course_id=course_id) if roster_lookup else None) or {}
        ids_by_name: dict[str, set[int]] = {}
        for uid, names in roster.items():
            for name in names:
                ids_by_name.setdefault(_name_key(name), set()).add(uid)

        resolved: list[Participant] = []
        pending: list[Participant] = []
        claimed: set[int] = set()
        for p in participants:
            by_session = {
                canvas_by_session[sid]
                for sid, _ in p.session_keys
                if _has_value(sid) and sid in canvas_by_session
            }
            uid = next(iter(by_session)) if len(by_session) == 1 else None
            if uid is not None:
                resolved.append(dataclasses.replace(p, user_id=uid))
                claimed.add(uid)
            else:
                pending.append(p)

        unmatched = 0
        lost = 0  # unmatched participants that carry extra time or attempts
        for p in pending:
            candidates = ids_by_name.get(_name_key(p.full_name or ""), set()) - claimed
            if len(candidates) == 1:
                uid = next(iter(candidates))
                resolved.append(dataclasses.replace(p, user_id=uid))
                claimed.add(uid)
            else:
                unmatched += 1
                if _has_accommodation_data(p):
                    lost += 1

        if unmatched:
            warnings = getattr(self.repo, "lti_warnings", None)
            msg = (
                f"New quiz {quiz_id} (course {course_id}): {unmatched} of "
                f"{len(participants)} New Quiz participant(s) couldn't be matched to a "
                "Canvas student (no quiz session yet and no unique name match)"
            )
            if lost:
                msg += f", {lost} of them with extra time or attempts that are not shown."
            else:
                msg += ", so their extra time / attempts are not shown."
            if not roster:
                msg += " The course roster came back empty."
            logger.info(msg)
            # When nobody matches and nobody unmatched has anything set, the
            # participants are usually students not on this quiz (a copy
            # assigned to one student lists the whole course): no warning.
            # A partial miss, or any dropped extra time / attempts, is worth one.
            if warnings is not None and (lost or unmatched < len(participants)) and msg not in warnings:
                warnings.append(msg)
        return resolved

    # ----------------------------
    # Evaluation
    # ----------------------------

    def evaluate_models(
        self,
        *,
        accommodation_type: AccommodationType,
        ctx: EvaluationContext,
    ) -> AccommodationResult:
        """Look up and run the evaluator registered for (ctx.engine, accommodation_type). Returns a no-accommodation result if none is registered."""
        handler = self._evaluators.get((ctx.engine, accommodation_type))
        if handler is None:
            return AccommodationResult(False, {})
        return handler(ctx)

    # ----------------------------
    # Audit primitives
    # ----------------------------

    async def audit_quiz(
        self,
        *,
        course_id: int,
        quiz_id: int,
        engine: str,
        accommodation_types: Iterable[AccommodationType] | None = None,
        _course: Course | None = None,
        _quiz: Quiz | None = None,
    ) -> list[AuditRow]:
        """
        Audit all (or selected) accommodation types on a single quiz.

        Parameters
        ----------
        _course, _quiz:
            Pre-fetched objects passed down from the planner or
            ``audit_course`` to avoid redundant lookups.
        """
        if accommodation_types is None:
            requested = [
                AccommodationType.EXTRA_TIME,
                AccommodationType.EXTRA_ATTEMPT,
                AccommodationType.SPELL_CHECK,
            ]
        else:
            requested = list(accommodation_types)

        if engine != "new":
            requested = [a for a in requested if a != AccommodationType.SPELL_CHECK]

        quiz = _quiz or await self.repo.get_quiz(
            course_id=course_id, quiz_id=quiz_id, engine=engine,
        )
        if quiz is None:
            return []

        course = _course or _placeholder_course(course_id)

        ctx = await self._load_quiz_audit_context(
            course=course, quiz=quiz, engine=engine,
            accommodation_types=requested,
        )

        rows: list[AuditRow] = []
        for accommodation_type in requested:
            rows.extend(
                self._audit_accommodation_with_quiz_context(
                    ctx=ctx, accommodation_type=accommodation_type,
                )
            )
        return rows

    async def audit_course(
        self,
        *,
        course_id: int,
        engine: str,
        accommodation_types: Iterable[AccommodationType] | None = None,
        _course: Course | None = None,
        on_quiz: Callable[[int, int, Quiz | None], None] | None = None,
    ) -> list[AuditRow]:
        """
        Audit all quizzes in a course, ``QUIZ_CONCURRENCY`` at a time.

        Fetches the Course object once and passes it down to each quiz
        audit so course metadata populates every row without re-fetching.
        Rows come back in quiz-list order, however the quizzes finish. The
        first quiz to fail cancels the others and its error is raised as is.

        ``on_quiz(done, total, quiz)``, if given, is called once the quiz
        list is known (``done=0``, ``quiz=None``) and again as each quiz
        finishes, so callers can show progress inside a course.
        """
        quizzes = await self.repo.list_quizzes(course_id=course_id, engine=engine)
        types = list(accommodation_types) if accommodation_types is not None else None
        if on_quiz is not None:
            on_quiz(0, len(quizzes), None)

        course = _course
        # Look the course up by ID alone: the term isn't known here (the
        # old get_course(term_id=0) fallback turned every course down).
        by_id = getattr(self.repo, "get_course_by_id", None)
        if course is None and by_id is not None:
            try:
                course = await by_id(course_id)
            except Exception:
                course = None
        if course is None:
            course = _placeholder_course(course_id)

        results: list[list[AuditRow]] = [[] for _ in quizzes]
        limit = asyncio.Semaphore(QUIZ_CONCURRENCY)
        done = 0

        async def one(index: int, quiz: Quiz) -> None:
            nonlocal done
            async with limit:
                results[index] = await self.audit_quiz(
                    course_id=course_id,
                    quiz_id=quiz.quiz_id,
                    engine=engine,
                    accommodation_types=types,
                    _course=course,
                    _quiz=quiz,
                )
            done += 1
            if on_quiz is not None:
                on_quiz(done, len(quizzes), quiz)

        try:
            async with asyncio.TaskGroup() as group:
                for index, quiz in enumerate(quizzes):
                    group.create_task(one(index, quiz))
        except BaseExceptionGroup as eg:
            raise eg.exceptions[0]
        return [row for quiz_rows in results for row in quiz_rows]

    # ----------------------------
    # Convenience wrappers
    # (thin delegation to the planner for backward compatibility)
    # ----------------------------

    async def audit_term(
        self,
        *,
        term_id: int,
        engine: str,
        accommodation_types: Iterable[AccommodationType] | None = None,
        show_progress: bool = False,
    ) -> list[AuditRow]:
        """
        Audit all courses in a term.

        Delegates traversal to ``AuditPlanner`` so the planner owns the
        course list resolution and progress bar. Kept on the service for
        backward compatibility with existing callers and tests.
        """
        from tools.accommodations_audit.planner import AuditPlanner, AuditScope
        types = list(accommodation_types) if accommodation_types is not None else None
        scope = AuditScope(
            engine=engine,
            accommodation_types=types,
            term_id=term_id,
        )
        plan = await AuditPlanner(self.repo).build(scope)
        return await plan.execute(
            self,
            semaphore=self._semaphore,
            show_progress=show_progress,
        )

    async def audit_user(
        self,
        *,
        user_id: int,
        engine: str,
        accommodation_types: Iterable[AccommodationType] | None = None,
        term_id: int | None = None,
        course_id: int | None = None,
        quiz_id: int | None = None,
        show_progress: bool = False,
    ) -> list[AuditRow]:
        """
        Audit accommodations for a single user.

        Delegates traversal to ``AuditPlanner``. Kept on the service for
        backward compatibility with existing callers and tests.
        """
        from tools.accommodations_audit.planner import AuditPlanner, AuditScope
        types = list(accommodation_types) if accommodation_types is not None else None
        scope = AuditScope(
            engine=engine,
            accommodation_types=types,
            user_id=user_id,
            term_id=term_id,
            course_id=course_id,
            quiz_id=quiz_id,
        )
        plan = await AuditPlanner(self.repo).build(scope)
        return await plan.execute(
            self,
            semaphore=self._semaphore,
            show_progress=show_progress,
        )

    # ----------------------------
    # Row builders
    # ----------------------------

    def _build_spell_check_rows(self, *, ctx: QuizAuditContext) -> list[AuditRow]:
        """Build per-item audit rows for spell-check on essay questions."""
        if ctx.engine != "new":
            return []

        rows: list[AuditRow] = []
        for item in ctx.items:
            if item.interaction_type_slug != "essay":
                logger.debug(
                    "spell_check: skipping non-essay item item_id=%s quiz_id=%d",
                    item.item_id, ctx.quiz_id,
                )
                continue

            enabled = bool(item.essay_spell_check_enabled)
            rows.append(AuditRow(
                course_id=ctx.course_id,
                quiz_id=ctx.quiz_id,
                user_id=None,
                item_id=item.item_id,
                engine=ctx.engine,
                accommodation_type=AccommodationType.SPELL_CHECK,
                has_accommodation=enabled,
                details={"spell_check": enabled, "position": item.position},
                completed=None,
                enrollment_term_id=ctx.course.enrollment_term_id,
                course_name=ctx.course.name or None,
                course_code=ctx.course.course_code,
                sis_course_id=ctx.course.sis_course_id,
                quiz_title=ctx.quiz.title or None,
                quiz_due_at=ctx.quiz.due_at,
                quiz_lock_at=ctx.quiz.lock_at,
            ))

        return rows

    def _build_user_rows(
        self,
        *,
        ctx: QuizAuditContext,
        accommodation_type: AccommodationType,
    ) -> list[AuditRow]:
        """
        Build per-user audit rows for a given accommodation type.

        Routing:
          - EXTRA_TIME + new:     iterate participants (LTI data)
          - EXTRA_ATTEMPT + new:  iterate participants (LTI data, Moderate
                                  page) plus any submission with no participant
          - anything + classic:   iterate submissions
        """
        rows: list[AuditRow] = []

        enrollment_term_id = ctx.course.enrollment_term_id
        course_name        = ctx.course.name or None
        course_code        = ctx.course.course_code
        sis_course_id      = ctx.course.sis_course_id
        quiz_title         = ctx.quiz.title or None
        quiz_due_at        = ctx.quiz.due_at
        quiz_lock_at       = ctx.quiz.lock_at

        # --- New engine, EXTRA_TIME / EXTRA_ATTEMPT: source is participants ---
        participant_types = (AccommodationType.EXTRA_TIME, AccommodationType.EXTRA_ATTEMPT)
        if ctx.engine == "new" and accommodation_type in participant_types and (
            ctx.participants or accommodation_type == AccommodationType.EXTRA_TIME
        ):
            seen_users: set[int] = set()
            for participant in ctx.participants:
                seen_users.add(participant.user_id)
                submission = self._match_submission(
                    engine=ctx.engine,
                    participant=participant,
                    submissions_by_user=ctx.submissions_by_user,
                    submissions_by_session=ctx.submissions_by_session,
                )
                eval_ctx = self._build_evaluation_context(
                    engine=ctx.engine, participant=participant, submission=submission,
                )
                result = self.evaluate_models(
                    accommodation_type=accommodation_type, ctx=eval_ctx,
                )
                completed    = submission.date == "past" if submission else None
                attempts_left = submission.attempts_left if submission else None
                rows.append(AuditRow(
                    course_id=ctx.course_id, quiz_id=ctx.quiz_id,
                    user_id=participant.user_id, item_id=None,
                    engine=ctx.engine, accommodation_type=accommodation_type,
                    has_accommodation=result.has_accommodation,
                    details=result.details, completed=completed,
                    attempts_left=attempts_left,
                    enrollment_term_id=enrollment_term_id,
                    course_name=course_name, course_code=course_code,
                    sis_course_id=sis_course_id, quiz_title=quiz_title,
                    quiz_due_at=quiz_due_at, quiz_lock_at=quiz_lock_at,
                ))
            if accommodation_type == AccommodationType.EXTRA_TIME:
                return rows
            # Attempts: a submission whose student has no participant record
            # still counts (its Canvas extra_attempts value).
            submissions = [s for s in ctx.submissions if s.user_id not in seen_users]
        else:
            submissions = ctx.submissions

        # --- All other cases: source is submissions ---
        for submission in submissions:
            eval_ctx = self._build_evaluation_context(
                engine=ctx.engine, participant=None, submission=submission,
            )
            result = self.evaluate_models(
                accommodation_type=accommodation_type, ctx=eval_ctx,
            )
            rows.append(AuditRow(
                course_id=ctx.course_id, quiz_id=ctx.quiz_id,
                user_id=submission.user_id, item_id=None,
                engine=ctx.engine, accommodation_type=accommodation_type,
                has_accommodation=result.has_accommodation,
                details=result.details, completed=submission.date == "past",
                attempts_left=submission.attempts_left,
                enrollment_term_id=enrollment_term_id,
                course_name=course_name, course_code=course_code,
                sis_course_id=sis_course_id, quiz_title=quiz_title,
                quiz_due_at=quiz_due_at, quiz_lock_at=quiz_lock_at,
            ))

        return rows

    def _audit_accommodation_with_quiz_context(
        self,
        *,
        ctx: QuizAuditContext,
        accommodation_type: AccommodationType,
    ) -> list[AuditRow]:
        """Build audit rows for one accommodation type, routing spell-check to the per-item builder and everything else to the per-user builder."""
        if accommodation_type == AccommodationType.SPELL_CHECK:
            return self._build_spell_check_rows(ctx=ctx)
        return self._build_user_rows(ctx=ctx, accommodation_type=accommodation_type)

    # ----------------------------
    # Matching
    # ----------------------------

    def _match_submission(
        self,
        *,
        engine: str,
        participant: Participant,
        submissions_by_user: dict[int, Submission],
        submissions_by_session: dict[tuple[str | None, str | None], Submission],
    ) -> Submission | None:
        """
        Find the Submission that belongs to `participant`.

        New-engine quizzes are matched by session ID first (the most
        reliable link), falling back to a user_id match if no session
        match is found. Classic quizzes have no session concept, so
        they're matched by user_id directly.
        """
        if engine == "new":
            # The submission names the participant's latest session, so try them all.
            for key in participant.session_keys:
                submission = submissions_by_session.get(key)
                if submission is not None:
                    return submission
            return submissions_by_user.get(participant.user_id)
        if engine == "classic":
            return submissions_by_user.get(participant.user_id)
        return None

    # ----------------------------
    # Accommodation evaluators
    # ----------------------------

    def _evaluate_extra_time_new(self, ctx: EvaluationContext) -> AccommodationResult:
        """
        Extra-time check for new-engine quizzes.

        A student has the accommodation if either their timer multiplier
        is above 1x, or they have a positive extra-time-in-seconds grant
        on their Participant record. False (no accommodation) if there's
        no participant record at all.
        """
        p = ctx.participant
        if p is None:
            return AccommodationResult(False, {})
        has = (
            (p.timer_multiplier_enabled and (p.timer_multiplier_value or 0) > 1)
            or (p.extra_time_enabled and (p.extra_time_in_seconds or 0) > 0)
        )
        return AccommodationResult(has, {
            "timer_multiplier_value": p.timer_multiplier_value,
            "extra_time_in_seconds":  p.extra_time_in_seconds,
        })

    def _evaluate_extra_time_classic(self, ctx: EvaluationContext) -> AccommodationResult:
        """Extra-time check for classic quizzes: True if the submission's extra_time value is positive. False if there's no submission."""
        s = ctx.submission
        if s is None:
            return AccommodationResult(False, {})
        return AccommodationResult((s.extra_time or 0) > 0, {"extra_time": s.extra_time})

    def _evaluate_extra_attempts(self, ctx: EvaluationContext) -> AccommodationResult:
        """
        Extra-attempts check: True if the student was given any extra attempts.

        Classic quizzes (and New Quizzes without participant data) read the
        submission's ``extra_attempts``. For New Quizzes the participant
        record holds what was granted on the Moderate page, which the
        submission doesn't always reflect, so the larger of the two is used.
        False if there's neither a submission nor a participant.
        """
        s, p = ctx.submission, ctx.participant
        if s is None and p is None:
            return AccommodationResult(False, {})
        n = max((s.extra_attempts or 0) if s else 0, (p.extra_attempts or 0) if p else 0)
        return AccommodationResult(n > 0, {"extra_attempts": n})

# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _has_accommodation_data(p: Participant) -> bool:
    """True when a New Quiz participant has extra time, a timer multiplier or extra attempts set."""
    return bool(
        (p.extra_attempts or 0) > 0
        or (p.extra_time_enabled and (p.extra_time_in_seconds or 0) > 0)
        or (p.timer_multiplier_enabled and (p.timer_multiplier_value or 0) > 1)
    )


def _has_value(value) -> bool:
    """A real session ID (the model stores a missing one as None or the string 'None')."""
    return value is not None and str(value) not in ("", "None")


def _name_key(name: str) -> str:
    """Case-, accent-, punctuation- and spacing-insensitive form of a person's name."""
    folded = unicodedata.normalize("NFKD", name)
    folded = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", folded).split())


def _placeholder_course(course_id: int) -> Course:
    """
    Build a minimal Course when full course data is unavailable.

    Used for spot-check scenarios or JsonRepo where get_course_by_id
    is not available. Bucket 1 fields will be empty in resulting rows.
    """
    return Course(
        course_id=course_id, name="",
        course_code=None, sis_course_id=None,
        enrollment_term_id=None,
    )
