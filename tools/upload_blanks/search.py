"""
Fuzzy ranking for the course, assignment and student pickers.

Pure functions over lists already fetched from Canvas (see service.py), so
they're tested without any HTTP. Each returns ``{"match": item | None,
"options": [items...]}``: ``match`` is set only when the query clearly
identifies one item (exact ID / SIS ID / name, or a single result);
otherwise ``options`` holds the ranked candidates to pick from.

Ported from the original tool's ``canvas_search.py``.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz, utils

MAX_OPTIONS = 50
FUZZY_CUTOFF = 65


def _norm(value) -> str:
    """Lower-cased, trimmed text for exact comparisons ('' for None)."""
    return str(value or "").strip().lower()


def _field_score(query: str, field: str) -> float:
    """
    How well ``query`` matches one field, 0-100.

    Partial matching finds the query inside long names ("midterm" in
    "Complete Midterm II - Requires ..."); token-set matching breaks ties
    toward the closer name ("quiz 3" over "quiz 1").
    """
    p = utils.default_process
    partial = max(
        fuzz.partial_ratio(query, field, processor=p),
        fuzz.partial_token_sort_ratio(query, field, processor=p),
    )
    return 0.7 * partial + 0.3 * fuzz.token_set_ratio(query, field, processor=p)


def score(query: str, *fields) -> float:
    """Best fuzzy score (0-100) of ``query`` against any of the non-empty ``fields``."""
    return max((_field_score(query, str(f)) for f in fields if f), default=0)


def result(match=None, options=()) -> dict:
    """The standard search result shape, with options capped at MAX_OPTIONS."""
    return {"match": match, "options": list(options)[:MAX_OPTIONS]}


def course_code_variant(query: str) -> str:
    """
    The usual near-miss spelling of a course code: "HST106" or "HST 106" -> "HST-106".

    Returns the query unchanged when there's nothing to fix.
    """
    variant = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", "-", query).replace(" ", "-")
    return re.sub(r"-+", "-", variant)


def rank_courses(query: str, courses: list[dict]) -> dict:
    """
    Pick or rank courses already matched by Canvas's own search.

    An exact SIS ID (or, failing that, course code) match wins outright, as
    does a single result. Otherwise options are sorted best match first,
    with ties (e.g. every section of HST-106) newest term first.
    """
    qn = _norm(query)
    exact = [c for c in courses if _norm(c.get("sis_course_id")) == qn]
    if len(exact) != 1:
        exact = [c for c in courses if _norm(c.get("course_code")) == qn]
    if len(exact) == 1:
        return result(match=exact[0], options=courses)
    if len(courses) == 1:
        return result(match=courses[0], options=courses)

    ranked = sorted(courses, key=lambda c: c.get("term_start") or "", reverse=True)
    ranked.sort(key=lambda c: -score(query, c.get("sis_course_id"), c.get("course_code"), c.get("name")))
    return result(options=ranked)


def fuzzy_filter_courses(query: str, courses: list[dict]) -> list[dict]:
    """Courses whose SIS ID, code or name fuzzy-match ``query`` (the last-resort search over a whole term)."""
    return [
        c for c in courses
        if score(query, c.get("sis_course_id"), c.get("course_code"), c.get("name")) >= FUZZY_CUTOFF
    ]


def rank_assignments(query: str | None, assignments: list[dict]) -> dict:
    """Pick or rank a course's assignments by name; no query lists them all in course order."""
    q = (query or "").strip()
    if not q:
        return result(options=assignments)
    qn = _norm(q)
    exact = [a for a in assignments if qn in (str(a["id"]), _norm(a.get("name")))]
    if len(exact) == 1:
        return result(match=exact[0], options=exact)
    scored = sorted(((score(q, a.get("name")), a) for a in assignments), key=lambda sa: -sa[0])
    ranked = [a for s, a in scored if s >= FUZZY_CUTOFF]
    return result(match=ranked[0] if len(ranked) == 1 else None, options=ranked)


def rank_students(query: str | None, students: list[dict]) -> dict:
    """Pick or rank a course's students by name, SIS ID or login; no query lists them alphabetically."""
    q = (query or "").strip()
    if not q:
        return result(options=sorted(students, key=lambda s: s.get("sortable_name") or s.get("name") or ""))
    qn = _norm(q)
    exact = [
        s for s in students
        if qn in (str(s["id"]), _norm(s.get("sis_user_id")), _norm(s.get("login_id")), _norm(s.get("name")))
    ]
    if len(exact) == 1:
        return result(match=exact[0], options=exact)
    scored = sorted(
        ((score(q, s.get("name"), s.get("sortable_name"), s.get("sis_user_id"), s.get("login_id")), s)
         for s in students),
        key=lambda ss: -ss[0],
    )
    ranked = [s for sc, s in scored if sc >= FUZZY_CUTOFF]
    return result(match=ranked[0] if len(ranked) == 1 else None, options=ranked)
