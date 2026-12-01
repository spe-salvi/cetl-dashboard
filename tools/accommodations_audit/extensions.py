"""
extensions.py

The stand-alone "Extensions & attempts" report.

Lists every student who has been given, on a Canvas quiz (either engine;
never a plain assignment):

- a **date extension** -- an "Assign to" override naming the student whose
  due or available-until date is later than everyone else's (overrides
  that keep the same dates, pull them earlier, or belong to a quiz not
  assigned to Everyone -- split-test and make-up copies -- are left out); or
- **additional attempts** -- ``extra_attempts`` above zero on the
  student's quiz submission or, for New Quizzes, on the participant record
  the Moderate page writes to (read with the browser login).

There's no standard to compare against: CAS doesn't approve either one,
so the report is just what Canvas has, for staff to read.

Rows are ``AuditRow`` objects, like the CAS audit's, so the same enricher
(names, SIS IDs, term names) and test-student filter apply. Date-extension
rows use ``AccommodationType.DATE_EXTENSION`` and carry in ``details``:

    due_at / unlock_at / lock_at   the student's own dates
    compared_to_everyone           always "later" (see compare_to_everyone)

``quiz_due_at`` / ``quiz_lock_at`` on the row are everyone else's dates.
Additional-attempt rows come from the service's extra-attempt evaluator,
kept only where ``has_accommodation`` is true.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from tools.accommodations_audit.models.audit import AuditRow
from tools.accommodations_audit.models.canvas import QuizAssignment
from tools.accommodations_audit.repos.base import AccommodationType

# Dates this close count as the same. Canvas stores "11:59 PM" as either
# :59:00 or :59:59 depending on how it was entered, so an override set to
# the same day and time can differ from everyone's by 59 seconds.
_SAME_TIME = timedelta(minutes=1)


def _parse(ts: str | None) -> datetime | None:
    """Canvas ISO timestamp → aware datetime (None if missing or unreadable)."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def compare_to_everyone(quiz: QuizAssignment, override) -> str | None:
    """
    "later" if the override pushes the due or until date past everyone
    else's; "earlier" if it only pulls dates in; "same" if neither moves.
    None when there's nothing to compare -- the quiz isn't assigned to
    Everyone, or one side leaves both dates unset.
    """
    if quiz.only_visible_to_overrides:
        return None
    pairs = [
        (_parse(override.due_at), _parse(quiz.due_at)),
        (_parse(override.lock_at), _parse(quiz.lock_at)),
    ]
    later = earlier = compared = False
    for mine, theirs in pairs:
        if mine is not None and theirs is None:
            continue  # student gets a deadline everyone else lacks; not an extension
        if mine is None and theirs is not None:
            later = True  # student's window never closes
            compared = True
            continue
        if mine is None or theirs is None:
            continue
        compared = True
        if mine - theirs >= _SAME_TIME:
            later = True
        elif theirs - mine >= _SAME_TIME:
            earlier = True
    if later:
        return "later"
    if earlier:
        return "earlier"
    return "same" if compared else None


def extension_rows(
    quizzes: Iterable[QuizAssignment],
    *,
    course,
    engines: Iterable[str],
    quiz_id: int | None = None,
    user_ids: Iterable[int] | None = None,
) -> list[AuditRow]:
    """
    One date-extension row per (student override, student) on these
    quizzes, for overrides later than everyone else's dates only.

    ``engines`` limits to Classic/New; ``quiz_id`` to one quiz (with its
    engine also in ``engines``); ``user_ids`` to the searched students.
    """
    engine_set = set(engines)
    wanted_users = set(user_ids) if user_ids is not None else None
    rows: list[AuditRow] = []
    for quiz in quizzes:
        if quiz.engine not in engine_set:
            continue
        if quiz_id is not None and quiz.quiz_id != quiz_id:
            continue
        for override in quiz.overrides:
            if compare_to_everyone(quiz, override) != "later":
                continue
            for student_id in override.student_ids:
                if wanted_users is not None and student_id not in wanted_users:
                    continue
                rows.append(AuditRow(
                    course_id=quiz.course_id,
                    quiz_id=quiz.quiz_id,
                    user_id=student_id,
                    engine=quiz.engine,
                    accommodation_type=AccommodationType.DATE_EXTENSION,
                    has_accommodation=True,
                    details={
                        "due_at": override.due_at,
                        "unlock_at": override.unlock_at,
                        "lock_at": override.lock_at,
                        "compared_to_everyone": "later",
                    },
                    enrollment_term_id=getattr(course, "enrollment_term_id", None),
                    course_name=getattr(course, "name", None) or None,
                    course_code=getattr(course, "course_code", None),
                    sis_course_id=getattr(course, "sis_course_id", None),
                    quiz_title=quiz.title or None,
                    quiz_due_at=quiz.due_at,
                    quiz_lock_at=quiz.lock_at,
                ))
    return rows
