"""
report_scope.py

Glue between the stored approved-accommodations report and an audit run.

Two jobs:

1. REPORT-SCOPED PLANNING. When the user gives a term but no course, quiz
   or user, the audit's scope comes from the report itself: audit exactly
   the Canvas courses the report mentions (``build_report_plan``). Each
   report row names its course as a key like ``PHL-212-OL-C``, which is the
   tail of a Canvas ``sis_course_id`` (``202610-PHL-212-OL-C``), so the
   term's course list -- one cached call -- is indexed by that key and the
   report's keys are looked up in it exactly. No fuzzy matching.

2. COMPARISON SCOPING. Whatever scope an audit ran with, the report holds
   rows for every course and semester. Comparing all of them against a
   narrow search (one quiz, one student) would bury the answer in
   thousands of "not in scope" findings, so ``build_comparison`` first
   narrows the report to the part the audit could actually have seen:

       report / term   course key is among the audited courses
                       (report mode: already narrowed at planning time)
       course / quiz   course key is among the audited courses
       user            student is among the audited students, and -- if a
                       course was also given -- the course is audited too

   Rows left out are counted and returned (``scope``), never silently
   dropped; report courses that could not be found in the chosen term are
   listed by key so a typo or a not-yet-created course site is visible.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable

from tools.accommodations_audit.gold_standard import ApprovedAccommodation
from tools.accommodations_audit.planner import AuditStep, StepKind
from tools.accommodations_audit.reconciliation import (
    canvas_course_key_from_sis,
    reconcile,
)
from tools.accommodations_audit.repos.base import AccommodationType

logger = logging.getLogger(__name__)

MODE_REPORT = "report"
MODE_TERM = "term"
MODE_COURSE = "course"
MODE_USER = "user"


@dataclass
class ReportPlan:
    """The audit steps for a report-scoped run, plus which report rows to compare and which courses weren't found."""

    steps: list[AuditStep]
    records: list[ApprovedAccommodation]      # report rows kept for comparison
    unresolved_course_keys: list[str] = field(default_factory=list)
    total_records: int = 0


async def build_report_plan(
    repo,
    *,
    term_ids: Iterable[int],
    records: list[ApprovedAccommodation],
    engines: list[str],
    types: list[AccommodationType] | None,
) -> ReportPlan:
    """Plan an audit of exactly the courses the report mentions, within *term_ids*."""
    course_by_key: dict[str, Any] = {}
    for term_id in term_ids:
        for course in await repo.list_courses(term_id=term_id, engine=engines[0]):
            key = canvas_course_key_from_sis(course.sis_course_id)
            if key:
                course_by_key.setdefault(key, course)

    wanted = {r.course_key for r in records if r.course_key}
    resolved = {k for k in wanted if k in course_by_key}
    unresolved = sorted(wanted - resolved)

    steps = [
        AuditStep(
            kind=StepKind.COURSE,
            engine=engine,
            accommodation_types=types,
            course_id=course_by_key[key].course_id,
            course=course_by_key[key],
        )
        for engine in engines
        for key in sorted(resolved)
    ]
    # Rows whose course text didn't parse stay in: they can only be reported
    # as needs-review, and hiding them would hide a data-quality problem.
    kept = [r for r in records if r.course_key is None or r.course_key in resolved]

    logger.info(
        "Report plan: %d report row(s), %d course key(s) -> %d found in term, "
        "%d not found; %d step(s)",
        len(records), len(wanted), len(resolved), len(unresolved), len(steps),
    )
    return ReportPlan(
        steps=steps, records=kept,
        unresolved_course_keys=unresolved, total_records=len(records),
    )


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def audited_course_keys(
    rows: list[dict], steps: Iterable[AuditStep], quiz_catalog: Iterable[dict] = (),
) -> set[str]:
    """
    Course keys (e.g. ``PHL-212-OL-C``) the audit covered: from its rows,
    and from its planned steps so a course with no quizzes still counts.
    """
    keys: set[str] = set()
    for row in rows:
        key = canvas_course_key_from_sis(row.get("sis_course_id"))
        if key:
            keys.add(key)
    for step in steps:
        course = getattr(step, "course", None)
        key = canvas_course_key_from_sis(getattr(course, "sis_course_id", None))
        if key:
            keys.add(key)
    for quiz in quiz_catalog:
        key = canvas_course_key_from_sis(quiz.get("sis_course_id"))
        if key:
            keys.add(key)
    return keys


def audited_student_ids(rows: list[dict]) -> set[str]:
    """SIS IDs of every real student who appears in the audit rows."""
    ids: set[str] = set()
    for row in rows:
        sis = row.get("sis_user_id")
        if row.get("user_id") is not None and sis and str(sis).strip() not in ("", "None"):
            ids.add(str(sis).strip())
    return ids


def scope_records(
    records: list[ApprovedAccommodation],
    *,
    mode: str,
    course_keys: set[str],
    student_ids: set[str],
    course_given: bool = False,
) -> list[ApprovedAccommodation]:
    """Narrow report rows to the part of the report an audit of *mode* could see."""
    if mode == MODE_REPORT:
        return list(records)
    if mode == MODE_USER:
        return [
            r for r in records
            if r.student_id in student_ids
            and (not course_given or (r.course_key is not None and r.course_key in course_keys))
        ]
    # term sweep, course, quiz
    return [r for r in records if r.course_key is not None and r.course_key in course_keys]


def _finding_to_dict(f) -> dict[str, Any]:
    """Turn a ReconciliationFinding into a JSON-ready dict for the job result and API."""
    return {
        "kind": f.kind,
        "accommodation_type": f.accommodation_type.value,
        "student_id": f.student_id,
        "student_name": f.student_name,
        "course_key": f.course_key,
        "course_id": f.course_id,
        "course_name": f.course_name,
        "quiz_id": f.quiz_id,
        "quiz_title": f.quiz_title,
        "request_id": f.request_id,
        "note": f.note,
    }


def build_comparison(
    *,
    records: list[ApprovedAccommodation],
    rows: list[dict],
    mode: str,
    steps: Iterable[AuditStep] = (),
    course_given: bool = False,
    total_report_rows: int | None = None,
    unresolved_course_keys: Iterable[str] = (),
    quiz_catalog: list[dict[str, Any]] | None = None,
    searched_student_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """
    Reconcile *rows* against the in-scope part of *records*.

    Returns a JSON-ready dict: ``findings``, ``summary`` (same counters as
    ``reconcile``), and ``scope`` describing what was compared and what
    was left out.

    ``quiz_catalog`` (split tests) is passed through to ``reconcile``.
    ``searched_student_ids`` are the SIS IDs of the users a user search
    resolved to; they count as audited students even when the audit
    produced no rows for them (e.g. only split test was selected).
    """
    in_scope = scope_records(
        records,
        mode=mode,
        course_keys=audited_course_keys(rows, steps, quiz_catalog or ()),
        student_ids=audited_student_ids(rows) | {str(s).strip() for s in searched_student_ids if s},
        course_given=course_given,
    )
    result = reconcile(in_scope, rows, quiz_catalog)
    total = total_report_rows if total_report_rows is not None else len(records)

    return {
        "findings": [_finding_to_dict(f) for f in result.findings],
        "summary": {
            "approved_canvas_relevant": result.summary.approved_canvas_relevant,
            "ok": result.summary.ok,
            "missing": result.summary.missing,
            "extra": result.summary.extra,
            "ambiguous_course": result.summary.ambiguous_course,
            "unmatched_student": result.summary.unmatched_student,
            "course_not_in_scope": result.summary.course_not_in_scope,
            "possible_match": result.summary.possible_match,
        },
        "scope": {
            "mode": mode,
            "report_rows_total": total,
            "report_rows_compared": len(in_scope),
            "report_rows_out_of_scope": total - len(in_scope),
            "unresolved_course_keys": sorted(set(unresolved_course_keys)),
        },
    }
