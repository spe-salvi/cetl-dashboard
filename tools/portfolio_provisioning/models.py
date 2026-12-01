"""
Plain dataclasses shared across the provisioning flow: the sub-account
tree, Canvas user search candidates, and the outcome of provisioning
one professor's portfolio course.

Ported from the reference's ``app/models.py`` with no logic changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class SubAccount:
    """One Canvas sub-account (a college or department) from the portfolio account tree."""

    id: int
    name: str
    parent_account_id: Optional[int]


@dataclass
class UserCandidate:
    """One Canvas user returned by a professor search or an ID lookup."""

    id: int
    name: str
    email: Optional[str]
    login_id: Optional[str]
    sis_user_id: Optional[str]


@dataclass
class ProvisionRequest:
    """One row of input — either typed interactively or read from an Excel batch."""

    professor_query: str  # name, SIS ID, username, or email
    department_query: str
    # Optional overrides, e.g. from a "needs review" re-run where the
    # PM already resolved an earlier ambiguity by ID.
    user_id_override: Optional[int] = None
    sub_account_id_override: Optional[int] = None


@dataclass
class ProvisionResult:
    """What happened to one ProvisionRequest: who/where it resolved to, the new course, and success/needs-review/error."""

    request: ProvisionRequest
    user: Optional[UserCandidate] = None
    sub_account: Optional[SubAccount] = None
    course_id: Optional[int] = None
    course_code: Optional[str] = None
    success: bool = False
    needs_review: bool = False
    error: Optional[str] = None
    # Populated only when needs_review is True: display strings for
    # whatever Canvas/the sub-account tree returned as candidates, so
    # a report or UI can show them without re-running resolution.
    candidates: Optional[list[str]] = None
    # Parallel to `candidates` — the real Canvas user ID or sub-account
    # ID behind each display string, in the same order, so a caller
    # (e.g. the API) can resubmit with the chosen one as an override.
    candidate_ids: Optional[list[int]] = None


@dataclass
class RunSummary:
    """Tally of a whole run's outcomes; ported from the reference and not currently used by the API flow."""

    dry_run: bool
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    provisioned: int = 0
    failed: int = 0
    needs_review: int = 0
    results: list[ProvisionResult] = field(default_factory=list)
