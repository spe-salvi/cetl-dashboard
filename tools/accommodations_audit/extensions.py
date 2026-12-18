"""
extensions.py

The stand-alone "Extensions & attempts" report.

Lists every student who has been given, on a Canvas quiz (either engine;
never a plain assignment):

- a **date extension** -- an "Assign to" override naming the student whose
  due or available-until date is later than the dates the student would
  otherwise get: their section's override when the quiz has dates set per
  section, else everyone's. Overrides that keep the same dates or pull
  them earlier are left out, and so are overrides on a quiz the student
  could not otherwise see (one assigned only to named students: split-test
  and make-up copies); or
- **additional attempts** -- ``extra_attempts`` above zero on the
  student's quiz submission or, for New Quizzes, on the participant record
  the Moderate page writes to (read with the browser login).

There's no standard to compare against: CAS doesn't approve either one,
so the report is just what Canvas has, for staff to read.

Rows are ``AuditRow`` objects, like the CAS audit's, so the same enricher
(names, SIS IDs, term names) and test-student filter apply. Date-extension
rows use ``AccommodationType.DATE_EXTENSION`` and carry in ``details``:

    due_at / unlock_at / lock_at   the student's own dates
    compared_to_everyone           always "later" (kept for older clients)
    compared_with                  "everyone" or "section": whose dates the
                                   student's were compared with

``quiz_due_at`` / ``quiz_lock_at`` on the row are those usual dates (the
section's or everyone's). Additional-attempt rows come from the service's
extra-attempt evaluator, kept only where ``has_accommodation`` is true.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Mapping, NamedTuple

from tools.accommodations_audit.models.audit import AuditRow
from tools.accommodations_audit.models.canvas import QuizAssignment
from tools.accommodations_audit.repos.base import AccommodationType

# Dates this close count as the same. Canvas stores "11:59 PM" as either
# :59:00 or :59:59 depending on how it was entered, so an override set to
# the same day and time can differ from everyone's by 59 seconds.
_SAME_TIME = timedelta(minutes=1)


class UsualDates(NamedTuple):
    """The dates a student gets without an individual override, and whose they are."""

    due_at: str | None
    lock_at: str | None
    source: str  # "everyone" or "section"


def _parse(ts: str | None) -> datetime | None:
    """Canvas ISO timestamp → aware datetime (None if missing or unreadable)."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def _latest(values: Iterable[str | None]) -> str | None:
    """
    The most lenient of several due / until dates: the latest, or None
    (no date at all) if any of them is unset.
    """
    best: str | None = None
    best_dt: datetime | None = None
    for value in values:
        dt = _parse(value)
        if dt is None:
            return None
        if best_dt is None or dt > best_dt:
            best, best_dt = value, dt
    return best


def usual_dates(quiz: QuizAssignment, section_ids: Iterable[int] = ()) -> UsualDates | None:
    """
    The due and available-until dates a student in these sections gets
    when they have no individual override.

    Canvas gives a student the dates of every section (or course-wide)
    override that applies to them, the most lenient when there are several;
    only a student with none of those gets everyone's dates. None when the
    quiz isn't assigned to Everyone and no section override reaches the
    student: then the student sees the quiz only through their own
    override, so there is nothing to compare it with.
    """
    sections = set(section_ids)
    applicable = [
        o for o in quiz.section_overrides
        if o.section_id is None or o.section_id in sections
    ]
    if applicable:
        source = "section" if any(o.section_id is not None for o in applicable) else "everyone"
        return UsualDates(
            due_at=_latest(o.due_at for o in applicable),
            lock_at=_latest(o.lock_at for o in applicable),
            source=source,
        )
    if quiz.only_visible_to_overrides:
        return None
    return UsualDates(due_at=quiz.due_at, lock_at=quiz.lock_at, source="everyone")


def compare_dates(override, due_at: str | None, lock_at: str | None) -> str | None:
    """
    "later" if the override pushes the due or until date past these dates;
    "earlier" if it only pulls dates in; "same" if neither moves. None when
    one side leaves both dates unset.
    """
    pairs = [
        (_parse(override.due_at), _parse(due_at)),
        (_parse(override.lock_at), _parse(lock_at)),
    ]
    later = earlier = compared = False
    for mine, theirs in pairs:
        if mine is not None and theirs is None:
            continue  # student gets a deadline the others lack; not an extension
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


def compare_to_everyone(quiz: QuizAssignment, override) -> str | None:
    """
    ``compare_dates`` against the dates a student in no section override
    gets (everyone's, or a course-wide override's). None when there are
    none: the quiz isn't assigned to Everyone.
    """
    usual = usual_dates(quiz)
    if usual is None:
        return None
    return compare_dates(override, usual.due_at, usual.lock_at)


def extension_rows(
    quizzes: Iterable[QuizAssignment],
    *,
    course,
    engines: Iterable[str],
    quiz_id: int | None = None,
    user_ids: Iterable[int] | None = None,
    sections_by_student: Mapping[int, Iterable[int]] | None = None,
) -> list[AuditRow]:
    """
    One date-extension row per (student override, student) on these
    quizzes, where the override is later than the student's usual dates.

    ``engines`` limits to Classic/New; ``quiz_id`` to one quiz (with its
    engine also in ``engines``); ``user_ids`` to the searched students.
    ``sections_by_student`` (Canvas user ID -> section IDs) is needed for
    quizzes with dates set per section; a student missing from it is
    compared with everyone's dates.
    """
    engine_set = set(engines)
    wanted_users = set(user_ids) if user_ids is not None else None
    sections_by_student = sections_by_student or {}
    rows: list[AuditRow] = []
    for quiz in quizzes:
        if quiz.engine not in engine_set:
            continue
        if quiz_id is not None and quiz.quiz_id != quiz_id:
            continue
        for override in quiz.overrides:
            for student_id in override.student_ids:
                if wanted_users is not None and student_id not in wanted_users:
                    continue
                usual = usual_dates(quiz, sections_by_student.get(student_id, ()))
                if usual is None:
                    continue
                if compare_dates(override, usual.due_at, usual.lock_at) != "later":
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
                        "compared_with": usual.source,
                    },
                    enrollment_term_id=getattr(course, "enrollment_term_id", None),
                    course_name=getattr(course, "name", None) or None,
                    course_code=getattr(course, "course_code", None),
                    sis_course_id=getattr(course, "sis_course_id", None),
                    quiz_title=quiz.title or None,
                    quiz_due_at=usual.due_at,
                    quiz_lock_at=usual.lock_at,
                ))
    return rows


def needs_sections(quizzes: Iterable[QuizAssignment]) -> bool:
    """True when any of these quizzes has dates set for a particular section."""
    return any(o.section_id is not None for q in quizzes for o in q.section_overrides)
