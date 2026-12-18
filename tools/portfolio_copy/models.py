"""
Plain dataclasses shared by both source modes (sub-account listing and
username search). email/username are only populated for search-mode
profiles (Tenure & Promotion) — they stay None for sub-account-mode
profiles (Faculty Awards), where there's no email to look one up from.

Ported from the reference's ``app/models.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class Course:
    """One source portfolio course as read from Canvas."""

    id: int
    name: str
    course_code: str


@dataclass
class CopyResult:
    """
    Outcome for one portfolio: copied, planned (dry run), not found, or
    failed. dest_id is set whenever a destination course exists in Canvas,
    including a failed copy whose empty course had already been created.
    """

    source_id: Optional[int]
    source_code: Optional[str]
    dest_id: Optional[int]
    success: bool
    error: Optional[str] = None
    email: Optional[str] = None
    username: Optional[str] = None
    # Overwrite runs only: IDs of old courses in the destination with the
    # same code as this copy. In a dry run, the ones that would be deleted;
    # in a real run, the ones that were deleted.
    deleted_ids: list[int] = field(default_factory=list)


@dataclass
class RunSummary:
    """Totals and per-portfolio results for one run; the service fills it in and the orchestrator turns it into the job result."""

    dry_run: bool
    profile: str
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    portfolios_scanned: int = 0
    portfolios_not_found: int = 0
    copies_succeeded: int = 0
    copies_failed: int = 0
    # Overwrite runs: old destination courses deleted (or, in a dry run,
    # that would be deleted) because a new copy replaced them.
    overwrite: bool = False
    old_courses_deleted: int = 0
    # Labels of source sub-accounts whose course list could not be fetched.
    sub_accounts_failed: list[str] = field(default_factory=list)
    results: list[CopyResult] = field(default_factory=list)
