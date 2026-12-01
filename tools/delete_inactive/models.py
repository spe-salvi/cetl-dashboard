"""
Domain models for delete_inactive.

Ported from the reference's ``app/models.py`` / ``app/filters.py`` with no
logic changes. Courses and raw enrollments stay as plain Canvas JSON dicts
(matching the dict-based convention used elsewhere in this migration, e.g.
publish_courses) rather than being wrapped in dataclasses of their own;
only the record types this tool actually builds up — a targeted
enrollment and the aggregate run summary — get dataclasses.

Also absorbs the delete_inactive_late reference tool's one substantive
addition: an optional cutoff-timestamp predicate (``is_before_cutoff``)
folded into ``filter_targetable`` as a third, optional check rather than
duplicated into a whole separate tool — delete_inactive_late shared its
Canvas-fetch/filter/term-config code with delete_inactive near verbatim,
so this stayed one tool with one optional field. See docs/HISTORY.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

logger = logging.getLogger(__name__)

# Maps Canvas enrollment type to SIS import role value.
ROLE_MAP: dict[str, str] = {
    "StudentEnrollment": "student",
    "TeacherEnrollment": "teacher",
    "TaEnrollment": "ta",
    "ObserverEnrollment": "observer",
    "DesignerEnrollment": "designer",
}


def is_target_enrollment(enrollment: dict) -> bool:
    """
    True if this enrollment meets deletion criteria.

    Targets ALL inactive enrollments regardless of role — students,
    teachers, TAs, observers, designers, etc.
    """
    return enrollment.get("enrollment_state") == "inactive"


def can_rollback(enrollment: dict) -> bool:
    """
    True if a SIS rollback row can be generated for this enrollment.

    Both sis_user_id and sis_section_id must be present. Enrollments
    without these fields cannot be restored via SIS import and are
    excluded from deletion entirely — this tool never deletes what it
    can't undo.
    """
    return bool(enrollment.get("sis_user_id") and enrollment.get("sis_section_id"))


def _parse_ts(raw: str | None) -> datetime | None:
    """Parse a Canvas ISO-8601 timestamp to a tz-aware UTC datetime, or None."""
    if not raw:
        return None
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)


def is_before_cutoff(enrollment: dict, cutoff: datetime | None) -> bool:
    """
    True if this enrollment's updated_at is a safe proxy for "went inactive
    before cutoff" — i.e. cutoff is unset (no cutoff filtering requested),
    or updated_at is present and strictly less than cutoff.

    Ported from the delete_inactive_late reference's core safety argument:
    Canvas doesn't expose *when* an enrollment transitioned to inactive,
    only its current state and updated_at. The active→inactive transition
    is itself a write, so the true transition time T always satisfies
    T <= updated_at; therefore updated_at < cutoff guarantees T < cutoff.
    This never over-deletes — it may under-delete if something else
    touched the enrollment after the transition (e.g. a nightly SIS
    import bumping updated_at), which is the safe direction to be wrong
    in. An enrollment with no updated_at can't be compared safely and is
    never targeted when a cutoff is active.
    """
    if cutoff is None:
        return True
    updated_at = _parse_ts(enrollment.get("updated_at"))
    if updated_at is None:
        return False
    return updated_at < cutoff


class EnrollmentOutcome(str, Enum):
    """What happened to one targeted enrollment, once the run reaches phase 5."""

    TARGETED = "targeted"  # dry run — would be deleted
    DELETED = "deleted"
    FAILED = "failed"


@dataclass(slots=True)
class TargetedEnrollment:
    """
    One inactive enrollment that passed filter_targetable() and is a
    rollback-safe candidate for deletion.

    Built once per enrollment during phase 2, then carried through
    phases 3-5: a rollback CSV row is derived from it, and its
    ``outcome``/``detail`` are filled in during phase 5 (or left as
    TARGETED for a dry run).
    """

    enrollment_id: int
    user_id: int
    course_id: int
    course_name: str
    sis_course_id: str | None
    sis_section_id: str
    sis_user_id: str
    role: str
    outcome: EnrollmentOutcome = EnrollmentOutcome.TARGETED
    detail: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def sis_role(self) -> str:
        """The SIS-import role name for this enrollment's Canvas type (e.g. StudentEnrollment -> student)."""
        return ROLE_MAP.get(self.role, self.role.lower())

    def rollback_row(self) -> dict:
        """
        The SIS-import row that restores this enrollment. Status reflects
        its state at time of deletion — matches the format expected by a
        Canvas SIS enrollments import.
        """
        return {
            "user_id": self.sis_user_id,
            "role": self.sis_role,
            "section_id": self.sis_section_id,
            "status": "inactive",
        }

    def to_row(self) -> dict:
        """One row of the downloadable audit report."""
        return {
            "course_id": self.course_id,
            "sis_course_id": self.sis_course_id or "",
            "course_name": self.course_name,
            "enrollment_id": self.enrollment_id,
            "user_id": self.user_id,
            "sis_user_id": self.sis_user_id,
            "sis_section_id": self.sis_section_id,
            "role": self.sis_role,
            "status": self.outcome.value,
            "detail": self.detail,
            "timestamp": self.timestamp,
        }


def build_targeted_enrollment(course: dict, enrollment: dict) -> TargetedEnrollment:
    """Build a TargetedEnrollment from a raw Canvas course + enrollment pair. Caller must verify can_rollback() first."""
    return TargetedEnrollment(
        enrollment_id=enrollment["id"],
        user_id=enrollment["user_id"],
        course_id=course["id"],
        course_name=course.get("name", ""),
        sis_course_id=course.get("sis_course_id"),
        sis_section_id=enrollment["sis_section_id"],
        sis_user_id=enrollment["sis_user_id"],
        role=enrollment["type"],
    )


def filter_targetable(
    course: dict, enrollments: list[dict], cutoff: datetime | None = None,
) -> tuple[list[TargetedEnrollment], int]:
    """
    Split a course's inactive enrollments into (targetable, skipped_count).

    Targetable: passes is_target_enrollment(), can_rollback(), AND — when a
        cutoff is given — is_before_cutoff(). Safe to delete — a rollback
        row can be generated, and (with a cutoff) the enrollment can't have
        gone inactive too recently to be in scope for a catch-up run. See
        is_before_cutoff()'s docstring for why updated_at is a safe proxy
        for the active->inactive transition time, and why a null
        updated_at is never targeted once a cutoff is active — ported
        from the delete_inactive_late reference, folded in here as an
        optional third check rather than as a separate tool (see
        docs/HISTORY.md's session log for the merge rationale).
    Skipped: fails any check — logged as a warning, never deleted, and
        not written to any output (matching the reference, which only
        logs skips rather than surfacing them in the rollback file or
        run report).
    """
    targetable: list[TargetedEnrollment] = []
    skipped = 0

    for e in enrollments:
        if not is_target_enrollment(e):
            # Shouldn't happen given API-level filtering, but guards
            # against unexpected Canvas API behavior changes.
            logger.warning(
                "Enrollment %s skipped: not inactive (role=%s, state=%s) — "
                "possible API filter drift",
                e.get("id"), e.get("type"), e.get("enrollment_state"),
            )
            skipped += 1
        elif not can_rollback(e):
            logger.warning(
                "Enrollment %s skipped: missing SIS identifiers "
                "(sis_user_id=%s, sis_section_id=%s) — cannot generate "
                "rollback row, will not delete",
                e.get("id"), e.get("sis_user_id"), e.get("sis_section_id"),
            )
            skipped += 1
        elif not is_before_cutoff(e, cutoff):
            logger.debug(
                "Enrollment %s not targeted: updated_at %s not before cutoff %s "
                "(user=%s, section=%s)",
                e.get("id"), e.get("updated_at"), cutoff.isoformat() if cutoff else None,
                e.get("sis_user_id"), e.get("sis_section_id"),
            )
            skipped += 1
        else:
            targetable.append(build_targeted_enrollment(course, e))

    return targetable, skipped


@dataclass(slots=True)
class RunSummary:
    """The aggregate result of one full delete_inactive run."""

    term_key: str
    term_label: str
    dry_run: bool
    cutoff: datetime | None = None  # None = ordinary run; set = "late" catch-up run
    courses_scanned: int = 0
    enrollments_found: int = 0
    enrollments_targeted: int = 0
    enrollments_skipped: int = 0
    deletions_succeeded: int = 0
    deletions_failed: int = 0
    rollback_available: bool = False
    config_stale_warning: str | None = None
