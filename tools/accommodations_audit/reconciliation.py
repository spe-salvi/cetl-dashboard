"""
Reconciles the official approved-accommodations report against a
completed Canvas audit run.

This is what makes the tool an *audit* rather than a report: the gold
standard (``gold_standard.py``) says what the Center for Academic Success
(CAS) approved;
this module checks whether Canvas actually reflects it, and separately
flags anything configured in Canvas that no approval covers.

Join strategy
-------------
Two keys carry the join: the student's SIS/Banner ID (``sis_user_id`` on
the Canvas side, ``student_id`` on the gold-standard side) and the
normalized course key (see ``gold_standard.extract_course_key`` and
``canvas_course_key_from_sis`` below — both produce the same
``SUBJECT-NUMBER[-MODALITY]-SECTION`` string from their respective raw
formats).

Both keys are exact-match, deliberately. A fuzzy match that's wrong
produces a false compliance finding — either hiding a real gap (matched
the wrong course, called it fine) or manufacturing a fake one (failed to
match a real course, called it missing). Every gold-standard record that
doesn't cleanly resolve is reported as its own finding kind
(``unmatched_student``, ``course_not_in_scope``, ``ambiguous_course``)
rather than silently dropped or silently forced into a match.

Grain and finding kinds
------------------------
For ``extra_time`` (a per-student Canvas setting), findings are emitted
per (student, course, quiz) — the same grain as the
underlying audit rows, since a student can have the accommodation
correctly set on one quiz and missing on another.

For ``spell_check``, Canvas exposes this as a per-quiz-item
configuration flag with no student attribution — the tool has no way to
know Canvas's spell-check state for *this specific student* versus any
other student taking the same quiz. Findings are still emitted per
(course, quiz), but they answer "is this quiz configured for spell
check at all", not "is it configured for this student". This is a real
limitation of what Canvas exposes, not a shortcut taken here — every
``spell_check`` finding carries a note saying so. A course with no
New-Quizzes items to check (never audited, or classic-only — spell
check doesn't apply to classic quizzes) is reported as
``course_not_in_scope``, never ``missing``: neither case is a confirmed
compliance gap, so it must not read as one.

For ``split_test``, Canvas has no setting at all: a split test is separate
copies of the quiz made for the student (see ``split_tests.py``). Findings
are per matching quiz, graded from the course's quiz list (the
``quiz_catalog`` argument): ``ok`` for a clear match, ``possible_match``
for one that follows only part of the naming convention, ``missing`` when
no quiz in the course looks like one.

``extra`` findings (configured in Canvas, no approval found) are only
computed for ``extra_time``. There's no student to attribute an
unexplained ``spell_check`` configuration to, and extra attempts aren't
part of the CAS report (they have their own stand-alone report).

Finding kinds
-------------
- ``ok``                  — approved, and Canvas reflects it
- ``missing``              — approved, but Canvas does not reflect it (the headline finding)
- ``extra``                 — configured in Canvas, no matching approval found (secondary finding)
- ``possible_match``        — split test only: a quiz that might be the student's split copy; check it
- ``ambiguous_course``      — student matched, but the course text matched by subject/number only, not exactly — possible section or modality mismatch, not auto-compared
- ``unmatched_student``     — the SIS ID isn't in the audited roster at all
- ``course_not_in_scope``   — student matched, but not in the specific course the approval names (or the course text didn't parse, or this accommodation type wasn't evaluated for that student/course in this audit run)
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from tools.accommodations_audit.gold_standard import ApprovedAccommodation
from tools.accommodations_audit.repos.base import AccommodationType
from tools.accommodations_audit.split_tests import MATCH, find_split_quizzes


def canvas_course_key_from_sis(sis_course_id: str | None) -> str | None:
    """
    Derive the normalized course key from a Canvas SIS course ID.

    ``"202120-BUS-601-OL-1A"`` → ``"BUS-601-OL-1A"`` (the leading
    all-digit term-code segment is stripped). Produces the same format
    as ``gold_standard.extract_course_key`` so the two sides compare
    with plain string equality.
    """
    if not sis_course_id:
        return None
    parts = str(sis_course_id).split("-")
    if parts and parts[0].isdigit():
        parts = parts[1:]
    if not parts:
        return None
    return "-".join(parts).upper()


def _subject_number(course_key: str) -> str:
    """The first two hyphen-joined tokens of a course key — subject + catalog number."""
    return "-".join(course_key.split("-")[:2])


@dataclass
class ReconciliationFinding:
    """One line of the reconciliation output — a single (approval, Canvas state) comparison."""

    kind: str  # see module docstring for the full set
    accommodation_type: AccommodationType
    student_id: str
    student_name: str | None
    course_key: str | None
    course_id: int | None
    course_name: str | None
    quiz_id: int | None
    quiz_title: str | None
    request_id: str | None  # gold-standard Request # this traces to; None for "extra" findings
    note: str | None = None


@dataclass
class ReconciliationSummary:
    """How many findings of each kind, plus how many approved records were checked."""

    approved_canvas_relevant: int
    ok: int
    missing: int
    extra: int
    ambiguous_course: int
    unmatched_student: int
    course_not_in_scope: int
    possible_match: int = 0


@dataclass
class ReconciliationResult:
    """Everything ``reconcile`` returns: the individual findings and their counts."""

    findings: list[ReconciliationFinding]
    summary: ReconciliationSummary


def reconcile(
    gold_standard: list[ApprovedAccommodation],
    audit_rows: list[dict[str, Any]],
    quiz_catalog: list[dict[str, Any]] | None = None,
) -> ReconciliationResult:
    """
    Join approved accommodations against completed audit rows.

    ``audit_rows`` is the serialized row list from a completed audit job
    (``job.result["rows"]``) — plain dicts in the shape ``_serialise_row``
    produces, not ``AuditRow`` instances. Reconciliation is a pure
    in-memory join; it makes no Canvas API calls of its own; the audit
    must already have run.

    ``quiz_catalog`` is every quiz in the audited courses (entries from
    ``split_tests.catalog_entry``); only split-test approvals use it. When
    it's None, split-test approvals are reported as not checked.
    """
    # --- Build indices from the audit rows ---

    # (sis_user_id, course_key, accommodation_type) -> rows, for extra_time/extra_attempt
    rows_by_user_course_type: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    # sis_user_id -> set of course_keys the student has any row for
    course_keys_by_user: dict[str, set[str]] = defaultdict(set)
    # (course_key, quiz_id) -> True if any item in that quiz has spell_check configured
    spell_check_by_quiz: dict[tuple[str, int], bool] = {}
    spell_check_quiz_titles: dict[tuple[str, int], str | None] = {}
    # course_key -> (course_id, course_name), for any course seen at all
    course_info_by_key: dict[str, tuple[int | None, str | None]] = {}
    # course_key -> quizzes in that course (split-test lookups)
    quizzes_by_course_key: dict[str, list[dict]] | None = None
    if quiz_catalog is not None:
        quizzes_by_course_key = defaultdict(list)
        for quiz in quiz_catalog:
            ck = canvas_course_key_from_sis(quiz.get("sis_course_id"))
            if ck:
                quizzes_by_course_key[ck].append(quiz)
                course_info_by_key.setdefault(ck, (quiz.get("course_id"), quiz.get("course_name")))

    for row in audit_rows:
        course_key = canvas_course_key_from_sis(row.get("sis_course_id"))
        if course_key:
            course_info_by_key.setdefault(course_key, (row.get("course_id"), row.get("course_name")))

        atype = row.get("accommodation_type")

        if row.get("user_id") is not None and row.get("sis_user_id"):
            sis_user = str(row["sis_user_id"]).strip()
            if course_key:
                course_keys_by_user[sis_user].add(course_key)
                if atype:
                    rows_by_user_course_type[(sis_user, course_key, atype)].append(row)

        elif row.get("item_id") is not None and atype == AccommodationType.SPELL_CHECK.value:
            if course_key and row.get("quiz_id") is not None:
                key = (course_key, row["quiz_id"])
                spell_check_by_quiz[key] = spell_check_by_quiz.get(key, False) or bool(
                    row.get("has_accommodation")
                )
                spell_check_quiz_titles.setdefault(key, row.get("quiz_title"))

    findings: list[ReconciliationFinding] = []
    counts: Counter[str] = Counter()
    matched_keys: set[tuple[str, str, str]] = set()

    def add(kind: str, **kwargs) -> None:
        """Record one finding and bump its kind's counter."""
        counts[kind] += 1
        findings.append(ReconciliationFinding(kind=kind, **kwargs))

    # --- Walk the approved records ---

    for rec in gold_standard:
        atype_value = rec.accommodation_type.value

        if rec.accommodation_type == AccommodationType.SPLIT_TEST:
            _reconcile_split_test(rec, quizzes_by_course_key, course_info_by_key, add)
            continue

        if rec.accommodation_type == AccommodationType.SPELL_CHECK:
            if not rec.course_key:
                add(
                    "course_not_in_scope", accommodation_type=rec.accommodation_type,
                    student_id=rec.student_id, student_name=rec.student_name,
                    course_key=None, course_id=None, course_name=None,
                    quiz_id=None, quiz_title=None, request_id=rec.request_id,
                    note="Could not parse a course from the gold standard row's Course field.",
                )
                continue

            quiz_keys = [k for k in spell_check_by_quiz if k[0] == rec.course_key]
            course_id, course_name = course_info_by_key.get(rec.course_key, (None, None))

            if not quiz_keys:
                # Two distinct situations collapse here, deliberately: the
                # course was never in the audited scope, or it was audited
                # but has no New Quizzes items (spell check is inapplicable
                # to classic quizzes — see service.py's engine/type table).
                # Neither is a confirmed compliance gap, so this must not
                # be reported as "missing" — that would flag something
                # Canvas may be structurally unable to do as a failure.
                add(
                    "course_not_in_scope", accommodation_type=rec.accommodation_type,
                    student_id=rec.student_id, student_name=rec.student_name,
                    course_key=rec.course_key, course_id=course_id, course_name=course_name,
                    quiz_id=None, quiz_title=None, request_id=rec.request_id,
                    note=(
                        "No New Quizzes items found to check spell-check configuration "
                        "on — either this course wasn't in the audited scope, or it has "
                        "no New Quizzes (spell check only applies to that engine, not "
                        "classic quizzes). Not reported as missing, since neither case "
                        "is a confirmed gap."
                    ),
                )
                continue

            for qk in quiz_keys:
                has = spell_check_by_quiz[qk]
                add(
                    "ok" if has else "missing", accommodation_type=rec.accommodation_type,
                    student_id=rec.student_id, student_name=rec.student_name,
                    course_key=rec.course_key, course_id=course_id, course_name=course_name,
                    quiz_id=qk[1], quiz_title=spell_check_quiz_titles.get(qk),
                    request_id=rec.request_id,
                    note=(
                        "Spell-check is a quiz-configuration setting, not attributable to a "
                        "specific student in Canvas — this reflects whether the quiz has it "
                        "enabled at all, for any student."
                    ),
                )
            continue

        # --- extra_time / extra_attempt path ---

        sis_user = rec.student_id
        if sis_user not in course_keys_by_user:
            add(
                "unmatched_student", accommodation_type=rec.accommodation_type,
                student_id=sis_user, student_name=rec.student_name,
                course_key=rec.course_key, course_id=None, course_name=None,
                quiz_id=None, quiz_title=None, request_id=rec.request_id,
                note="No Canvas rows found for this student's SIS ID in the audited scope.",
            )
            continue

        if not rec.course_key:
            add(
                "course_not_in_scope", accommodation_type=rec.accommodation_type,
                student_id=sis_user, student_name=rec.student_name,
                course_key=None, course_id=None, course_name=None,
                quiz_id=None, quiz_title=None, request_id=rec.request_id,
                note="Could not parse a course from the gold standard row's Course field.",
            )
            continue

        student_courses = course_keys_by_user[sis_user]
        if rec.course_key not in student_courses:
            target_subject_number = _subject_number(rec.course_key)
            candidates = sorted(
                ck for ck in student_courses if _subject_number(ck) == target_subject_number
            )
            if candidates:
                add(
                    "ambiguous_course", accommodation_type=rec.accommodation_type,
                    student_id=sis_user, student_name=rec.student_name,
                    course_key=rec.course_key, course_id=None, course_name=None,
                    quiz_id=None, quiz_title=None, request_id=rec.request_id,
                    note=(
                        f"Student has a course matching subject/number but not the exact "
                        f"section: found {candidates}, approval names {rec.course_key!r}. "
                        f"Not auto-compared — verify manually."
                    ),
                )
            else:
                add(
                    "course_not_in_scope", accommodation_type=rec.accommodation_type,
                    student_id=sis_user, student_name=rec.student_name,
                    course_key=rec.course_key, course_id=None, course_name=None,
                    quiz_id=None, quiz_title=None, request_id=rec.request_id,
                    note=f"Student found in the audited scope, but not in course {rec.course_key!r}.",
                )
            continue

        key = (sis_user, rec.course_key, atype_value)
        matched_rows = rows_by_user_course_type.get(key, [])
        if not matched_rows:
            add(
                "course_not_in_scope", accommodation_type=rec.accommodation_type,
                student_id=sis_user, student_name=rec.student_name,
                course_key=rec.course_key,
                course_id=course_info_by_key.get(rec.course_key, (None, None))[0],
                course_name=course_info_by_key.get(rec.course_key, (None, None))[1],
                quiz_id=None, quiz_title=None, request_id=rec.request_id,
                note=(
                    f"Student and course matched, but no {atype_value!r} rows were "
                    f"evaluated for this pair. Either this accommodation type wasn't "
                    f"part of the audit, or the quiz data couldn't be read (for New "
                    f"Quizzes, check the audit warnings for quizzes whose LTI "
                    f"participant data failed to load)."
                ),
            )
            continue

        matched_keys.add(key)
        for row in matched_rows:
            add(
                "ok" if row.get("has_accommodation") else "missing",
                accommodation_type=rec.accommodation_type,
                student_id=sis_user, student_name=rec.student_name,
                course_key=rec.course_key,
                course_id=row.get("course_id"), course_name=row.get("course_name"),
                quiz_id=row.get("quiz_id"), quiz_title=row.get("quiz_title"),
                request_id=rec.request_id,
            )

    # --- Extra findings: configured in Canvas, no approval covers it ---
    # Only for extra_time/extra_attempt — spell_check has no student to attribute to.

    for (sis_user, course_key, atype_value), rows in rows_by_user_course_type.items():
        if (sis_user, course_key, atype_value) in matched_keys:
            continue
        for row in rows:
            if not row.get("has_accommodation"):
                continue
            add(
                "extra", accommodation_type=AccommodationType(atype_value),
                student_id=sis_user, student_name=row.get("user_name"),
                course_key=course_key,
                course_id=row.get("course_id"), course_name=row.get("course_name"),
                quiz_id=row.get("quiz_id"), quiz_title=row.get("quiz_title"),
                request_id=None,
                note="Configured in Canvas, but no matching approved request was found.",
            )

    summary = ReconciliationSummary(
        approved_canvas_relevant=len(gold_standard),
        ok=counts["ok"],
        missing=counts["missing"],
        extra=counts["extra"],
        ambiguous_course=counts["ambiguous_course"],
        unmatched_student=counts["unmatched_student"],
        course_not_in_scope=counts["course_not_in_scope"],
        possible_match=counts["possible_match"],
    )
    return ReconciliationResult(findings=findings, summary=summary)


def _reconcile_split_test(rec, quizzes_by_course_key, course_info_by_key, add) -> None:
    """Findings for one split-test approval, from the course's quiz list."""
    base = dict(
        accommodation_type=rec.accommodation_type,
        student_id=rec.student_id, student_name=rec.student_name,
        course_key=rec.course_key, request_id=rec.request_id,
    )
    if not rec.course_key:
        add("course_not_in_scope", course_id=None, course_name=None,
            quiz_id=None, quiz_title=None,
            note="Could not parse a course from the gold standard row's Course field.",
            **base)
        return

    course_id, course_name = course_info_by_key.get(rec.course_key, (None, None))
    quizzes = None if quizzes_by_course_key is None else quizzes_by_course_key.get(rec.course_key)
    if not quizzes:
        add("course_not_in_scope", course_id=course_id, course_name=course_name,
            quiz_id=None, quiz_title=None,
            note=(
                "No graded quizzes were read for this course (it wasn't audited, it "
                "has no graded quizzes yet, or split test wasn't one of the selected "
                "types), so the split test couldn't be checked."
            ),
            **base)
        return

    candidates = find_split_quizzes(
        first_name=rec.first_name, last_name=rec.last_name,
        student_sis_id=rec.student_id, quizzes=quizzes,
    )
    matches = [c for c in candidates if c.confidence == MATCH]
    shown = matches or candidates
    if not shown:
        add("missing", course_id=course_id, course_name=course_name,
            quiz_id=None, quiz_title=None,
            note=(
                f"None of the course's {len(quizzes)} graded quiz(zes) is titled with "
                f"the student's name and a part (e.g. 'Midterm - {rec.student_name} "
                f"Part 1'), and none is assigned only to this student. The split "
                f"copies may not have been made yet."
            ),
            **base)
        return
    for c in shown:
        add("ok" if c.confidence == MATCH else "possible_match",
            course_id=c.quiz.get("course_id"),
            course_name=c.quiz.get("course_name") or course_name,
            quiz_id=c.quiz.get("quiz_id"), quiz_title=c.quiz.get("title"),
            note=c.reason, **base)
