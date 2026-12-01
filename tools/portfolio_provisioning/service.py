"""
Ties fuzzy resolution (matching.py) and Canvas calls (canvas_ops.py)
together into the end-to-end provisioning flow, for one request at a
time.

Department and professor resolution are deliberately asymmetric:
  - Departments are matched client-side (fuzzy score against the
    cached sub-account tree) — there's no server-side search for this.
  - Professors are matched server-side (Canvas's own search_term) and
    resolved by candidate COUNT, not a score: 0 = not found, 1 =
    confident, 2+ = ambiguous. See matching.py's module docstring.

Disambiguation is injected as a callback rather than hardcoded to a
particular UI, so the same service works under:
  - the single-hire API route (passes a callback that always defers,
    surfacing candidates back to the frontend as an
    ambiguous_professor/ambiguous_department response)
  - Excel batch mode (passes a callback that always returns None,
    routing every ambiguous row to "needs review" instead of blocking
    — see ProvisionResult.needs_review)

Ported from the reference's ``app/service.py`` with the Canvas calls
swapped from the reference's own aiohttp client to canvas_ops.py's
shared-client-based functions.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable, Optional

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.portfolio_provisioning import canvas_ops
from tools.portfolio_provisioning.config import course_code, course_name
from tools.portfolio_provisioning.exceptions import (
    DepartmentAmbiguousError,
    DepartmentNotFoundError,
    UserAmbiguousError,
    UserNotFoundError,
)
from tools.portfolio_provisioning.matching import ScoredMatch, is_confident, match_department
from tools.portfolio_provisioning.models import ProvisionRequest, ProvisionResult, SubAccount, UserCandidate

logger = logging.getLogger(__name__)


def _format_user_candidate(c: UserCandidate) -> str:
    """Human-readable label for a professor candidate: name plus whichever identifier is available."""
    name = c.name or f"Canvas user {c.id}"
    extra = c.email or c.sis_user_id or c.login_id
    return f"{name} ({extra})" if extra else name


# Department disambiguation: shown with fuzzy scores.
ChooseDepartment = Callable[[list[ScoredMatch]], Awaitable[Optional[ScoredMatch]]]
# Professor disambiguation: Canvas's own search results, no score —
# see matching.py's module docstring for why.
ChooseProfessor = Callable[[list[UserCandidate]], Awaitable[Optional[UserCandidate]]]


class ProvisioningService:
    """Resolves professors and departments and, outside dry run, creates and staffs portfolio courses; one instance per run."""

    def __init__(
        self,
        canvas: CanvasClient,
        portfolio_root_account_id: int,
        user_search_root_account_id: int,
        confidence_threshold: float,
        choose_department: ChooseDepartment,
        choose_professor: ChooseProfessor,
    ) -> None:
        """Store the Canvas client, the two root account IDs, the match threshold and the disambiguation callbacks."""
        self._canvas = canvas
        self._portfolio_root_account_id = portfolio_root_account_id
        self._user_search_root_account_id = user_search_root_account_id
        self._threshold = confidence_threshold
        self._choose_department = choose_department
        self._choose_professor = choose_professor
        self._tree_cache: list[SubAccount] | None = None

    async def _get_tree(self) -> list[SubAccount]:
        """Fetch the sub-account tree once per service instance (i.e. once per run) and reuse it for every request."""
        if self._tree_cache is None:
            self._tree_cache = await canvas_ops.get_sub_account_tree(
                self._canvas, self._portfolio_root_account_id
            )
        return self._tree_cache

    async def resolve_department(self, query: str) -> SubAccount:
        """
        Fuzzy-match `query` against the cached sub-account tree, then
        drop anything scoring below the confidence threshold before
        doing anything else with it: a low-quality match isn't worth
        surfacing as a candidate, let alone auto-resolving to. If
        exactly one match clears the bar, return it. If two or more do
        (and they're close enough to each other to be a real choice —
        see is_confident), defer to the disambiguation callback. If
        none do, raise DepartmentNotFoundError.
        """
        if not query or not query.strip():
            raise DepartmentNotFoundError("Department is blank.")

        tree = await self._get_tree()
        all_matches = match_department(query, tree)
        matches = [m for m in all_matches if m.score >= self._threshold]
        if not matches:
            raise DepartmentNotFoundError(
                f"No sub-account matched '{query}' with sufficient confidence "
                f"(threshold: {self._threshold:.0f})."
            )

        if is_confident(matches, self._threshold):
            return matches[0].candidate

        chosen = await self._choose_department(matches)
        if chosen is None:
            raise DepartmentAmbiguousError(
                f"Department '{query}' is ambiguous.", candidates=matches
            )
        return chosen.candidate

    async def resolve_professor(self, query: str) -> UserCandidate:
        """
        Search the institution root account (NOT the portfolio
        sub-tree root — a new hire has no association there yet) for
        `query` and resolve by result count: 0 -> not found, 1 ->
        confident, 2+ -> defer to the disambiguation callback showing
        Canvas's own results as-is (no client-side re-ranking).
        """
        if not query or not query.strip():
            raise UserNotFoundError("Professor is blank.")

        candidates = await canvas_ops.search_users(
            self._canvas, self._user_search_root_account_id, query
        )
        if not candidates:
            raise UserNotFoundError(f"No Canvas user matched '{query}'.")
        if len(candidates) == 1:
            return candidates[0]

        chosen = await self._choose_professor(candidates)
        if chosen is None:
            raise UserAmbiguousError(
                f"Professor '{query}' is ambiguous.", candidates=candidates
            )
        return chosen

    async def provision_one(self, request: ProvisionRequest, dry_run: bool) -> ProvisionResult:
        """
        Resolve professor + department for one request, then (unless
        dry_run) create the portfolio course and enroll the professor
        as an active teacher. Never raises for expected failure modes
        (not-found, ambiguous, Canvas errors) — those come back as a
        ProvisionResult with success=False or needs_review=True so a
        batch run can continue past one bad row.
        """
        result = ProvisionResult(request=request)

        try:
            if request.user_id_override is not None:
                # Fetch the real record rather than stubbing one from
                # just the ID — course_code() below needs a real
                # login_id, which a stub wouldn't have.
                user = await canvas_ops.get_user(self._canvas, request.user_id_override)
            else:
                user = await self.resolve_professor(request.professor_query)
            result.user = user

            if request.sub_account_id_override is not None:
                tree = await self._get_tree()
                sub_account = next(
                    (sa for sa in tree if sa.id == request.sub_account_id_override),
                    None,
                )
                # Safety guard: an override ID (typed in a sheet's ID
                # column, or a typo) must name a sub-account inside the
                # portfolio tree, or the course would be created wherever
                # that ID happens to point in Canvas.
                if sub_account is None:
                    result.error = (
                        f"Sub-account {request.sub_account_id_override} is not inside the portfolio "
                        f"account tree (account {self._portfolio_root_account_id}); refusing to create a course there."
                    )
                    return result
            else:
                sub_account = await self.resolve_department(request.department_query)
            result.sub_account = sub_account

        except DepartmentAmbiguousError as exc:
            result.needs_review = True
            result.error = str(exc)
            result.candidates = [m.candidate.name for m in exc.candidates]
            result.candidate_ids = [m.candidate.id for m in exc.candidates]
            return result
        except UserAmbiguousError as exc:
            result.needs_review = True
            result.error = str(exc)
            result.candidates = [_format_user_candidate(c) for c in exc.candidates]
            result.candidate_ids = [c.id for c in exc.candidates]
            return result
        except (DepartmentNotFoundError, UserNotFoundError) as exc:
            result.error = str(exc)
            return result
        except (CanvasApiError, httpx.TransportError) as exc:
            # A lookup failed in Canvas: a 404 for a bad user_id_override,
            # a 403/5xx on the user search or sub-account tree, or a
            # network error that outlasted the client's retries. Report it
            # on this row instead of letting it end the whole batch.
            if request.user_id_override is not None and result.user is None:
                result.error = f"Couldn't look up user ID {request.user_id_override}: {exc}"
            else:
                result.error = f"Canvas lookup failed: {exc}"
            return result

        # course_code() needs the professor's real Canvas login ID
        # (e.g. login_id "AAult" -> course code "P-aault") — it's
        # already the institution's established naming pattern for
        # portfolio courses, not something to reconstruct from the
        # display name.
        if not user.login_id:
            result.error = (
                f"Canvas has no login ID on file for '{user.name or request.professor_query}' "
                f"— can't build a course code without one."
            )
            return result

        code = course_code(user.login_id)
        name = course_name(user.name or request.professor_query)
        result.course_code = code

        if dry_run:
            result.success = True
            return result

        try:
            course_id = await canvas_ops.create_course(
                self._canvas, sub_account_id=sub_account.id, name=name, course_code=code,
            )
            result.course_id = course_id
            await canvas_ops.enroll_user(
                self._canvas, course_id=course_id, user_id=user.id,
                enrollment_type="TeacherEnrollment", enrollment_state="active",
            )
            result.success = True
        except Exception as exc:  # CanvasApiError, CourseCreationError, EnrollmentError
            logger.error("Provisioning failed for %s: %s", request.professor_query, exc)
            result.error = str(exc)

        return result

    async def run_batch(
        self,
        requests: list[ProvisionRequest],
        dry_run: bool,
        on_progress: Optional[Callable[[int, int, ProvisionResult], Awaitable[None]]] = None,
    ) -> list[ProvisionResult]:
        """
        Run provision_one for each request in order, reusing the same
        cached sub-account tree across all of them. If on_progress is
        given, it's awaited after each row with (completed_count,
        total_count, that row's result) — used to push progress
        updates (SSE event) without this method knowing or caring
        which.
        """
        results: list[ProvisionResult] = []
        total = len(requests)
        for i, request in enumerate(requests, start=1):
            result = await self.provision_one(request, dry_run=dry_run)
            results.append(result)
            if on_progress is not None:
                await on_progress(i, total, result)
        return results
