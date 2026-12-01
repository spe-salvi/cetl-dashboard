"""
split_tests.py

Find the quizzes that implement a student's split test.

CAS's "Tests Divided for Separate Days" accommodation has no Canvas
setting. Instead, the instructor copies the exam once per part and
assigns each copy to the student alone, titled by convention with the
original name, the student's name and the part:

    "Midterm Exam - Joe Smith (Part 1)"
    "Midterm Exam - Joe Smith (Part 2)"

So a split test is checked by looking at a course's quiz list, not at
any per-student setting. The convention is common but not universal, so
two signals are used and graded:

    match      the title names the student (first AND last name) and a
               part -- or the quiz is assigned only to this student and
               its title marks a part
    possible   one signal without the other: the quiz is assigned only to
               this student but the title doesn't say "Part 1/2"; the title
               has the student's last name and a part; or the title names
               the student but no part. Reported for a person to check.

"Assigned only to this student" means the quiz isn't assigned to
Everyone and every one of its overrides names only this student (no
section or group overrides). That catches copies titled some other way
("Midterm - Smith accommodation", "Midterm A/B").

Everything here is pure: the quiz catalog is read by orchestration and
passed in as plain dicts (see ``catalog_entry``), so the comparison can
also be recomputed later from a finished job's stored result.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

MATCH = "match"
POSSIBLE = "possible"

# "Part 1", "Pt. 2", "part II", "Section 1", "Day 2", "1 of 2", "1/2",
# "first half", "2nd half".
_PART_RE = re.compile(
    r"\b(?:part|pt\.?|section|sec\.?|day)\s*#?\s*(?:[1-9]|one|two|three|i{1,3}|iv)\b"
    r"|\b[1-9]\s*(?:/|of)\s*[1-9]\b"
    r"|\b(?:first|second|1st|2nd)\s+half\b",
    re.IGNORECASE,
)


def _fold(text: str | None) -> str:
    """Lowercase, strip accents, and turn hyphens/underscores/dots into spaces."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[-_.,]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _contains_name(title_folded: str, name: str | None) -> bool:
    """True if *name* appears in the (folded) title as whole words."""
    name_folded = _fold(name)
    if len(name_folded) < 2:
        return False
    return re.search(rf"\b{re.escape(name_folded)}\b", title_folded) is not None


def has_part_marker(title: str | None) -> bool:
    """True if the title says which part it is ("Part 1", "2 of 2", ...)."""
    return bool(title) and _PART_RE.search(str(title)) is not None


@dataclass(frozen=True)
class SplitQuizCandidate:
    """A quiz that looks like one part of a student's split test."""

    quiz: dict[str, Any]   # the catalog entry (see catalog_entry)
    confidence: str        # MATCH or POSSIBLE
    reason: str


def catalog_entry(quiz, *, course, student_only_sis_ids: Iterable[str] = ()) -> dict[str, Any]:
    """
    One quiz, as the comparison needs it, from a ``QuizAssignment``.

    ``student_only_sis_ids`` is the SIS ID of the one student the quiz is
    assigned to alone (empty when it's assigned more widely) -- resolved by
    the caller, which can look Canvas users up.
    """
    return {
        "course_id": quiz.course_id,
        "sis_course_id": getattr(course, "sis_course_id", None),
        "course_name": getattr(course, "name", None) or None,
        "quiz_id": quiz.quiz_id,
        "engine": quiz.engine,
        "title": quiz.title,
        "student_only_sis_ids": sorted(set(student_only_sis_ids)),
    }


def assigned_only_to(quiz) -> frozenset[int]:
    """
    The Canvas user ID(s) a ``QuizAssignment`` is assigned to exclusively.

    Empty unless the quiz is hidden from Everyone, has no section/group
    overrides, and its student overrides name exactly one student.
    """
    if not quiz.only_visible_to_overrides or quiz.other_override_count:
        return frozenset()
    ids = quiz.override_student_ids
    return ids if len(ids) == 1 else frozenset()


def find_split_quizzes(
    *,
    first_name: str | None,
    last_name: str | None,
    student_sis_id: str | None,
    quizzes: Iterable[dict[str, Any]],
) -> list[SplitQuizCandidate]:
    """Grade every quiz in a course as a match, a possible match, or neither."""
    found: list[SplitQuizCandidate] = []
    sis = str(student_sis_id).strip() if student_sis_id else None
    for quiz in quizzes:
        title = quiz.get("title") or ""
        folded = _fold(title)
        has_last = _contains_name(folded, last_name)
        has_first = _contains_name(folded, first_name)
        has_part = has_part_marker(title)
        only_this_student = bool(sis) and sis in (quiz.get("student_only_sis_ids") or [])

        if has_first and has_last and has_part:
            found.append(SplitQuizCandidate(quiz, MATCH, "Title names the student and a part."))
        elif only_this_student and has_part:
            found.append(SplitQuizCandidate(
                quiz, MATCH, "Assigned only to this student, and the title names a part.",
            ))
        elif only_this_student:
            found.append(SplitQuizCandidate(
                quiz, POSSIBLE,
                "Assigned only to this student, but the title doesn't say which part.",
            ))
        elif has_last and has_part:
            found.append(SplitQuizCandidate(
                quiz, POSSIBLE,
                "Title has the student's last name and a part, but not the first name.",
            ))
        elif has_first and has_last:
            found.append(SplitQuizCandidate(
                quiz, POSSIBLE, "Title names the student, but doesn't say which part.",
            ))
    return found
