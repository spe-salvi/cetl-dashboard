"""
Orchestrates a portfolio-copy run for a single profile (see
profiles.py). Handles both source modes:

    sub_accounts  — every course in one or more configured sub-accounts
                    is copied (e.g. Faculty Awards).
    search        — a caller-supplied list of emails is used to search
                    for each faculty member's portfolio by username
                    (e.g. Tenure & Promotion).

Both modes converge on the same copy step (_copy_one): create a course
in the profile's destination sub-account, then run a content migration
from the source into it, waiting for the migration to actually finish.

Ported from the reference's ``app/service.py``, with the Canvas calls
swapped from the reference's own aiohttp client to canvas_ops.py's
shared-client-based functions, and ``self.log.info(...)`` progress
calls replaced with ``job.emit("progress", ...)`` so a caller (the
orchestration layer) can stream per-portfolio status over SSE. Real
``logging`` calls (errors, warnings that aren't user-facing progress)
are kept as plain ``logger`` calls.

Preserves the documented ``RunSummary.env`` bugfix: ``run()`` takes
``env`` as an explicit argument and records exactly what was passed,
rather than ever hardcoding "live".
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import ElearningError

from tools.portfolio_copy import canvas_ops
from tools.portfolio_copy.exceptions import PortfolioNotFoundError
from tools.portfolio_copy.models import Course, CopyResult, RunSummary
from tools.portfolio_copy.profiles import CopyProfile

logger = logging.getLogger(__name__)

# Emits a progress event: emit_progress(event_type, **data) -> None. The
# service doesn't know or care whether this feeds an SSE stream, a
# plain logger, or nothing (tests pass a no-op).
ProgressEmitter = Callable[..., None]

# Errors one portfolio (or one sub-account listing) can hit that should be
# reported on that item and not fail the whole run: any tool/Canvas error,
# plus network errors that are still failing after the client's retries.
_ITEM_ERRORS = (ElearningError, httpx.TransportError)


def _parse_emails(emails: list[str]) -> list[tuple[str, str]]:
    """
    Convert a list of email addresses to (email, username) pairs. Strips
    whitespace, skips blank lines, and drops repeats (ignoring case) so a
    pasted list with a duplicate doesn't create two review copies.
    """
    pairs = []
    seen: set[str] = set()
    for raw in emails:
        email = raw.strip()
        if not email or email.lower() in seen:
            continue
        seen.add(email.lower())
        username = email.split("@")[0]
        pairs.append((email, username))
    return pairs


class PortfolioCopyService:
    """
    Copies portfolio courses into a profile's destination sub-account,
    using whichever source mode the profile specifies.

    dry_run=True  looks up/lists portfolios and plans copies but makes no changes.
    dry_run=False executes the create + copy calls.
    """

    def __init__(
        self,
        canvas: CanvasClient,
        profile: CopyProfile,
        emit: Optional[ProgressEmitter] = None,
        copy_poll_interval: float = 2.0,
        copy_timeout_seconds: float = 900.0,
    ) -> None:
        """Store the Canvas client, profile and progress callback; nothing is fetched until run()."""
        self._canvas = canvas
        self.profile = profile
        self._emit = emit or (lambda *_a, **_k: None)
        self.copy_poll_interval = copy_poll_interval
        self.copy_timeout_seconds = copy_timeout_seconds

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def run(
        self,
        dry_run: bool = True,
        env: str = "live",
        emails: Optional[list[str]] = None,
    ) -> RunSummary:
        """
        Execute (or simulate) the portfolio copy for this service's
        profile.

        emails is required (and only used) for search-mode profiles —
        raises ValueError if the active profile needs it and none was
        given.

        Returns a RunSummary with per-portfolio CopyResult records.
        """
        summary = RunSummary(dry_run=dry_run, env=env, profile=self.profile.key)
        mode = "DRY RUN" if dry_run else "EXECUTE"
        logger.info("=== %s Portfolio Copy | %s | env=%s ===", self.profile.label, mode, env)
        self._emit("start", profile=self.profile.key, mode=mode, env=env)
        self._emit(
            "progress",
            message=f"Copies will be created in account {self.profile.dest_sub_account_id}",
        )

        if self.profile.source_mode == "sub_accounts":
            await self._run_sub_accounts(summary, dry_run=dry_run)
        else:
            if not emails:
                raise ValueError(
                    f"The '{self.profile.key}' profile requires a list of emails "
                    "to search for, but none were given."
                )
            await self._run_search(summary, emails, dry_run=dry_run)

        self._log_summary(summary)
        return summary

    # ------------------------------------------------------------------
    # Source mode: sub_accounts
    # ------------------------------------------------------------------

    async def _run_sub_accounts(self, summary: RunSummary, dry_run: bool) -> None:
        """List every course in each of the profile's source sub-accounts and copy each one. A sub-account that fails to fetch is logged and skipped, not fatal to the run."""
        for label, sub_account_id in (self.profile.source_sub_accounts or {}).items():
            self._emit("progress", message=f"Processing sub-account: {label} (id={sub_account_id})")
            try:
                courses = await canvas_ops.get_courses(self._canvas, sub_account_id)
            except _ITEM_ERRORS as exc:
                logger.error("Failed to fetch courses for %s: %s", label, exc)
                self._emit("warning", message=f"Failed to fetch courses for {label}: {exc}")
                summary.sub_accounts_failed.append(label)
                continue

            self._emit("progress", message=f"  Found {len(courses)} portfolio(s) in {label}")
            summary.portfolios_scanned += len(courses)

            for course in courses:
                result = await self._copy_one(course, dry_run=dry_run)
                summary.results.append(result)
                if result.success:
                    summary.copies_succeeded += 1
                else:
                    summary.copies_failed += 1

    # ------------------------------------------------------------------
    # Source mode: search
    # ------------------------------------------------------------------

    async def _run_search(self, summary: RunSummary, emails: list[str], dry_run: bool) -> None:
        """Search for each email's portfolio by username and copy it. A not-found or lookup-failed portfolio is recorded and counted, not fatal to the run."""
        pairs = _parse_emails(emails)
        self._emit("progress", message=f"Processing {len(pairs)} email(s)")

        for email, username in pairs:
            try:
                source = await canvas_ops.find_portfolio_by_username(
                    self._canvas, username, root_account_id=self.profile.root_account_id
                )
            except PortfolioNotFoundError as exc:
                logger.warning("NOT FOUND: %s — %s", email, exc)
                self._emit("progress", message=f"NOT FOUND: {email} — {exc}")
                summary.portfolios_not_found += 1
                summary.results.append(CopyResult(
                    source_id=None, source_code=None, dest_id=None,
                    success=False, error=str(exc),
                    email=email, username=username,
                ))
                continue
            except _ITEM_ERRORS as exc:
                logger.error("API error looking up %s: %s", email, exc)
                self._emit("progress", message=f"API error looking up {email}: {exc}")
                summary.portfolios_not_found += 1
                summary.results.append(CopyResult(
                    source_id=None, source_code=None, dest_id=None,
                    success=False, error=str(exc),
                    email=email, username=username,
                ))
                continue

            summary.portfolios_scanned += 1
            result = await self._copy_one(source, dry_run=dry_run, email=email, username=username)
            summary.results.append(result)
            if result.success:
                summary.copies_succeeded += 1
            else:
                summary.copies_failed += 1

    # ------------------------------------------------------------------
    # Shared copy step
    # ------------------------------------------------------------------

    async def _copy_one(
        self,
        source: Course,
        dry_run: bool,
        email: Optional[str] = None,
        username: Optional[str] = None,
    ) -> CopyResult:
        """
        Copy one portfolio course into the profile's destination
        sub-account, applying the profile's code/name transforms and
        waiting for the copy to actually finish.

        dry_run=True skips all Canvas writes and reports a simulated
        success. Any Canvas/tool error or network failure (including a
        copy that fails or times out on Canvas's side) is caught and
        reported as a failed CopyResult rather than aborting the run.
        If the empty destination course was already created when the
        copy failed, its ID is kept in dest_id so staff can find it.
        """
        new_code = self.profile.code_transform(source.course_code)
        new_name = self.profile.name_transform(source.name)

        self._emit(
            "progress",
            message=f"{email or ''} {username or ''} | {source.course_code} -> {new_code} (id={source.id})".strip(),
        )

        if dry_run:
            return CopyResult(
                source_id=source.id,
                source_code=source.course_code,
                dest_id=None,
                success=True,
                email=email,
                username=username,
            )

        dest_id: Optional[int] = None
        try:
            dest_id = await canvas_ops.create_course(
                self._canvas,
                sub_account_id=self.profile.dest_sub_account_id,
                name=new_name,
                course_code=new_code,
            )
            await canvas_ops.copy_course(
                self._canvas,
                dest_course_id=dest_id,
                source_course_id=source.id,
                poll_interval=self.copy_poll_interval,
                timeout_seconds=self.copy_timeout_seconds,
            )
            return CopyResult(
                source_id=source.id,
                source_code=source.course_code,
                dest_id=dest_id,
                success=True,
                email=email,
                username=username,
            )
        except _ITEM_ERRORS as exc:
            detail = str(exc) or exc.__class__.__name__
            if dest_id is not None:
                detail = f"Created empty course {dest_id} but the content copy failed: {detail}"
            logger.error("FAILED to copy %s (id=%d): %s", source.course_code, source.id, detail)
            self._emit("progress", message=f"  FAILED to copy {source.course_code} (id={source.id}): {detail}")
            return CopyResult(
                source_id=source.id,
                source_code=source.course_code,
                dest_id=dest_id,
                success=False,
                error=detail,
                email=email,
                username=username,
            )

    def _log_summary(self, summary: RunSummary) -> None:
        """Log the final run summary (mode, portfolio/copy counts, not-found emails for search mode) at INFO/WARNING level."""
        mode = "DRY RUN" if summary.dry_run else "EXECUTE"
        logger.info(
            "Run Summary [%s] profile=%s env=%s scanned=%d not_found=%d succeeded=%d failed=%d",
            mode, summary.profile, summary.env,
            summary.portfolios_scanned, summary.portfolios_not_found,
            summary.copies_succeeded, summary.copies_failed,
        )
        if summary.portfolios_not_found > 0:
            not_found = [r.email for r in summary.results if r.source_id is None and r.email]
            logger.warning("Not found: %s", ", ".join(not_found))
        if summary.sub_accounts_failed:
            logger.warning("Sub-accounts not scanned: %s", ", ".join(summary.sub_accounts_failed))
