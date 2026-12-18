"""
Unit tests for audit.planner.

Tests cover:
  - AuditScope construction (ID fields, query fields, mixed)
  - _has_queries() / _replace_scope() helpers
  - AuditPlanner.build() for all ID-based scope combinations:
      term, course, quiz, user, user+term, user+course, user+course+quiz
  - AuditPlanner.build() for query-based scopes:
      term_query, course_query, quiz_query, user_query (single + multiple)
  - Multi-user deduplication (_build_multi_user_plan):
      courses audited once per unique course, user_ids sets correct
  - Error cases: missing course_id with quiz_id, missing term_id with
      course_query, NotImplementedError on JsonRepo enrollment scope,
      ResolveError propagated from resolver
  - AuditPlan.course_count property
  - StepKind routing (COURSE vs USER vs QUIZ)

Uses a FakePlannerRepo that records calls and returns controllable data,
avoiding any network calls or real Canvas API dependency.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

import pytest

from tools.accommodations_audit.models.canvas import Course, Enrollment, Quiz, Term, User
from tools.accommodations_audit.planner import (
    AuditPlan,
    AuditPlanner,
    AuditScope,
    AuditStep,
    StepKind,
    _execute_step,
    _has_queries,
    _replace_scope,
)
from tools.accommodations_audit.repos.base import AccommodationType
from tools.accommodations_audit.resolver import ResolveError

# ---------------------------------------------------------------------------
# Fake repo
# ---------------------------------------------------------------------------

def _course(course_id: int, term_id: int = 117) -> Course:
    """A course in *term_id* with a generated name and code."""
    return Course(
        course_id=course_id,
        name=f"Course {course_id}",
        course_code=f"CRS-{course_id}",
        sis_course_id=None,
        enrollment_term_id=term_id,
    )

def _quiz(quiz_id: int, course_id: int = 12977) -> Quiz:
    """A classic quiz titled 'Quiz <id>'."""
    return Quiz(
        quiz_id=quiz_id,
        course_id=course_id,
        title=f"Quiz {quiz_id}",
        engine="classic",
        due_at=None,
        lock_at=None,
    )

def _user(user_id: int, name: str = "Test User") -> User:
    """A user whose SIS ID is their user ID."""
    return User(id=user_id, sortable_name=name, sis_user_id=str(user_id))

def _term(term_id: int, name: str = "Spring") -> Term:
    """A Term with the given ID and name."""
    return Term(term_id=term_id, name=name, sis_term_id=None)

def _enrollment(user_id: int, course_id: int) -> Enrollment:
    """An Enrollment linking a user to a course."""
    return Enrollment(user_id=user_id, course_id=course_id)

class FakePlannerRepo:
    """
    Minimal repo for planner tests. Supports all methods the planner calls:
    list_courses, list_quizzes, list_terms, list_enrollments, get_course_by_id,
    search_courses, search_users.

    All data is injected at construction. Methods record their call counts.
    """

    def __init__(
        self,
        *,
        courses: dict[int, list[Course]] | None = None,   # term_id → courses
        quizzes: dict[int, list[Quiz]] | None = None,      # course_id → quizzes
        terms: list[Term] | None = None,
        enrollments: dict[int, list[Enrollment]] | None = None,  # user_id → enrollments
        courses_by_id: dict[int, Course] | None = None,
        search_courses_result: list[Course] | None = None,
        search_users_result: list[User] | None = None,
    ):
        """Seed every lookup the planner might make and start empty call logs."""
        self._courses = courses or {}
        self._quizzes = quizzes or {}
        self._terms = terms or []
        self._enrollments = enrollments or {}
        self._courses_by_id = courses_by_id or {}
        self._search_courses_result = search_courses_result or []
        self._search_users_result = search_users_result or []
        # Call counters
        self.list_courses_calls: list[tuple] = []
        self.list_quizzes_calls: list[tuple] = []
        self.list_enrollments_calls: list[tuple] = []
        self.get_course_by_id_calls: list[int] = []
        self.search_courses_calls: list[tuple] = []
        self.search_users_calls: list[str] = []

    async def list_courses(self, *, term_id: int, engine: str) -> list[Course]:
        """Record the call and return the seeded courses for the term."""
        self.list_courses_calls.append((term_id, engine))
        return list(self._courses.get(term_id, []))

    async def list_quizzes(self, *, course_id: int, engine: str) -> list[Quiz]:
        """Record the call and return the seeded quizzes for the course."""
        self.list_quizzes_calls.append((course_id, engine))
        return list(self._quizzes.get(course_id, []))

    async def list_terms(self) -> list[Term]:
        """Return the seeded terms."""
        return list(self._terms)

    async def list_enrollments(
        self, user_id: int, *, term_id: int | None = None
    ) -> list[Enrollment]:
        """Record the call and return the user's enrollments, limited to the term's courses when a term is given."""
        self.list_enrollments_calls.append((user_id, term_id))
        enrollments = list(self._enrollments.get(user_id, []))
        if term_id is not None:
            # Simple simulation: filter by checking if any course exists in term
            term_course_ids = {c.course_id for c in self._courses.get(term_id, [])}
            enrollments = [e for e in enrollments if e.course_id in term_course_ids]
        return enrollments

    async def get_course_by_id(self, course_id: int) -> Optional[Course]:
        """Record the call and return the seeded course, if any."""
        self.get_course_by_id_calls.append(course_id)
        return self._courses_by_id.get(course_id)

    async def search_courses(self, query: str, *, term_id: int) -> list[Course]:
        """Record the search and return the seeded courses."""
        self.search_courses_calls.append((query, term_id))
        return list(self._search_courses_result)

    async def search_users(self, query: str) -> list[User]:
        """Record the search and return the seeded users."""
        self.search_users_calls.append(query)
        return list(self._search_users_result)

    # AccommodationRepo protocol stubs (not used by planner)
    async def list_participants(self, **kw): return []
    async def get_participant(self, **kw): return None
    async def list_submissions(self, **kw): return []
    async def get_submission(self, **kw): return None
    async def list_items(self, **kw): return []
    async def get_quiz(self, **kw): return None
    async def get_course(self, **kw): return None

# ---------------------------------------------------------------------------
# AuditScope helpers
# ---------------------------------------------------------------------------

def test_has_queries_false_for_id_only_scope():
    """A scope made only of IDs has nothing left to resolve."""
    scope = AuditScope(engine="classic", term_id=117)
    assert _has_queries(scope) is False

def test_has_queries_true_for_term_query():
    """A term name still needs resolving."""
    scope = AuditScope(engine="classic", term_query="Spring")
    assert _has_queries(scope) is True

def test_has_queries_false_when_query_has_corresponding_id():
    """If both term_id and term_query are set, query is already resolved."""
    scope = AuditScope(engine="classic", term_id=117, term_query="Spring")
    assert _has_queries(scope) is False

def test_has_queries_true_for_user_query():
    """A user search still needs resolving."""
    scope = AuditScope(engine="new", user_query="Testerson")
    assert _has_queries(scope) is True

def test_replace_scope_updates_fields():
    """_replace_scope returns a scope with the given fields changed."""
    scope = AuditScope(engine="classic", term_query="Spring")
    new_scope = _replace_scope(scope, term_id=117, term_query=None)
    assert new_scope.term_id == 117
    assert new_scope.term_query is None
    assert new_scope.engine == "classic"

def test_replace_scope_does_not_mutate_original():
    """_replace_scope leaves the original scope untouched."""
    scope = AuditScope(engine="classic", term_query="Spring")
    _replace_scope(scope, term_id=117, term_query=None)
    assert scope.term_id is None
    assert scope.term_query == "Spring"

# ---------------------------------------------------------------------------
# AuditPlan.course_count
# ---------------------------------------------------------------------------

def test_course_count_counts_course_and_user_steps():
    """course_count counts COURSE and USER steps but not QUIZ steps."""
    steps = [
        AuditStep(kind=StepKind.COURSE, engine="classic", accommodation_types=None, course_id=1),
        AuditStep(kind=StepKind.USER,   engine="classic", accommodation_types=None, course_id=2, user_id=5),
        AuditStep(kind=StepKind.QUIZ,   engine="classic", accommodation_types=None, course_id=3, quiz_id=9),
    ]
    scope = AuditScope(engine="classic", term_id=117)
    plan = AuditPlan(steps=steps, scope=scope)
    assert plan.course_count == 2

def test_course_count_zero_for_empty_plan():
    """An empty plan has a course_count of zero."""
    scope = AuditScope(engine="classic", term_id=117)
    assert AuditPlan(steps=[], scope=scope).course_count == 0

# ---------------------------------------------------------------------------
# build() — term scope
# ---------------------------------------------------------------------------

async def test_build_term_scope_produces_course_steps():
    """A term scope becomes one COURSE step per course in the term."""
    courses = [_course(12977), _course(12978), _course(12979)]
    repo = FakePlannerRepo(courses={117: courses})
    scope = AuditScope(engine="classic", term_id=117)
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 3
    assert all(s.kind == StepKind.COURSE for s in plan.steps)
    assert {s.course_id for s in plan.steps} == {12977, 12978, 12979}

async def test_build_term_scope_passes_course_objects():
    """Course objects pre-fetched from list_courses are passed into steps."""
    courses = [_course(12977)]
    repo = FakePlannerRepo(courses={117: courses})
    scope = AuditScope(engine="classic", term_id=117)
    plan = await AuditPlanner(repo).build(scope)

    assert plan.steps[0].course is not None
    assert plan.steps[0].course.course_id == 12977

async def test_build_term_scope_empty_term_returns_no_steps():
    """A term with no courses produces an empty plan."""
    repo = FakePlannerRepo(courses={})
    scope = AuditScope(engine="classic", term_id=999)
    plan = await AuditPlanner(repo).build(scope)
    assert plan.steps == []

# ---------------------------------------------------------------------------
# build() — course scope
# ---------------------------------------------------------------------------

async def test_build_course_scope_produces_single_course_step():
    """A course scope is a single COURSE step."""
    repo = FakePlannerRepo(courses_by_id={12977: _course(12977)})
    scope = AuditScope(engine="classic", course_id=12977)
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 1
    assert plan.steps[0].kind == StepKind.COURSE
    assert plan.steps[0].course_id == 12977

async def test_build_course_scope_with_user_produces_user_step():
    """A course plus a user becomes one USER step filtered to that user."""
    repo = FakePlannerRepo(courses_by_id={12977: _course(12977)})
    scope = AuditScope(engine="classic", course_id=12977, user_id=5961)
    plan = await AuditPlanner(repo).build(scope)

    assert plan.steps[0].kind == StepKind.USER
    assert plan.steps[0].user_id == 5961

# ---------------------------------------------------------------------------
# build() — quiz scope
# ---------------------------------------------------------------------------

async def test_build_quiz_scope_produces_quiz_step():
    """A course plus quiz is a single QUIZ step."""
    repo = FakePlannerRepo()
    scope = AuditScope(engine="classic", course_id=12977, quiz_id=48379)
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 1
    assert plan.steps[0].kind == StepKind.QUIZ
    assert plan.steps[0].quiz_id == 48379
    assert plan.steps[0].course_id == 12977

async def test_build_quiz_scope_carries_the_course():
    """A quiz step fetches its course, so rows get its name, SIS ID and term."""
    course = _course(12977)
    repo = FakePlannerRepo(courses_by_id={12977: course})
    for user_id in (None, 5961):
        scope = AuditScope(engine="classic", course_id=12977, quiz_id=48379, user_id=user_id)
        plan = await AuditPlanner(repo).build(scope)
        assert plan.steps[0].course is course
    assert repo.get_course_by_id_calls == [12977, 12977]

async def test_build_quiz_scope_survives_a_failed_course_fetch():
    """If the course can't be fetched the quiz step is still planned, just without it."""
    repo = FakePlannerRepo()

    async def broken(course_id):
        """Simulate a Canvas error."""
        raise RuntimeError("500")

    repo.get_course_by_id = broken
    plan = await AuditPlanner(repo).build(AuditScope(engine="classic", course_id=12977, quiz_id=48379))
    assert plan.steps[0].kind == StepKind.QUIZ and plan.steps[0].course is None

async def test_build_quiz_scope_with_user_produces_user_step():
    """A quiz plus a user becomes a USER step."""
    repo = FakePlannerRepo()
    scope = AuditScope(engine="classic", course_id=12977, quiz_id=48379, user_id=5961)
    plan = await AuditPlanner(repo).build(scope)

    assert plan.steps[0].kind == StepKind.USER
    assert plan.steps[0].quiz_id == 48379
    assert plan.steps[0].user_id == 5961

async def test_build_quiz_without_course_raises_value_error():
    """A quiz ID without a course is rejected with ValueError."""
    repo = FakePlannerRepo()
    scope = AuditScope(engine="classic", quiz_id=48379)
    with pytest.raises(ValueError, match="course_id"):
        await AuditPlanner(repo).build(scope)

# ---------------------------------------------------------------------------
# build() — user scope (enrollment traversal)
# ---------------------------------------------------------------------------

async def test_build_user_scope_resolves_enrollments():
    """A user scope becomes one USER step per enrolled course."""
    enrollments = [_enrollment(5961, 12977), _enrollment(5961, 12978)]
    repo = FakePlannerRepo(enrollments={5961: enrollments})
    scope = AuditScope(engine="classic", user_id=5961)
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 2
    assert all(s.kind == StepKind.USER for s in plan.steps)
    assert all(s.user_id == 5961 for s in plan.steps)
    assert {s.course_id for s in plan.steps} == {12977, 12978}

async def test_build_user_scope_deduplicates_same_course():
    """A user enrolled in the same course twice (different sections) → one step."""
    enrollments = [_enrollment(5961, 12977), _enrollment(5961, 12977)]
    repo = FakePlannerRepo(enrollments={5961: enrollments})
    scope = AuditScope(engine="classic", user_id=5961)
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 1
    assert plan.steps[0].course_id == 12977

async def test_build_user_scope_no_enrollments_returns_empty_plan():
    """A user with no active enrollments produces an empty plan."""
    repo = FakePlannerRepo(enrollments={})
    scope = AuditScope(engine="classic", user_id=99999)
    plan = await AuditPlanner(repo).build(scope)
    assert plan.steps == []

async def test_build_user_scope_raises_for_repo_without_list_enrollments():
    """JsonRepo doesn't have list_enrollments — should raise NotImplementedError."""
    from tools.accommodations_audit.repos.json_repo import JsonRepo
    from pathlib import Path
    DUMPS = Path(__file__).resolve().parent.parent.parent / "dumps"
    repo = JsonRepo(
        submission_path=DUMPS / "classic_submissions.json",
        quizzes_path=DUMPS / "classic_quizzes.json",
        courses_path=DUMPS / "courses.json",
    )
    scope = AuditScope(engine="classic", user_id=9448)
    with pytest.raises(NotImplementedError):
        await AuditPlanner(repo).build(scope)

async def test_build_user_term_scope_filters_enrollments_by_term():
    """user_id + term_id should only audit courses in that term."""
    term_courses = [_course(12977, term_id=117)]
    other_courses = [_course(12978, term_id=116)]
    enrollments_5961 = [_enrollment(5961, 12977), _enrollment(5961, 12978)]
    repo = FakePlannerRepo(
        courses={117: term_courses, 116: other_courses},
        enrollments={5961: enrollments_5961},
    )
    scope = AuditScope(engine="classic", user_id=5961, term_id=117)
    plan = await AuditPlanner(repo).build(scope)

    # Only course 12977 is in term 117
    assert len(plan.steps) == 1
    assert plan.steps[0].course_id == 12977

# ---------------------------------------------------------------------------
# build() — query-based scopes (fuzzy search)
# ---------------------------------------------------------------------------

async def test_build_term_query_resolves_and_fans_out():
    """term_query matching two terms → steps for courses in both terms."""
    terms = [_term(116, "2025-2026 - Fall"), _term(117, "2025-2026 - Spring")]
    courses_116 = [_course(12900, term_id=116)]
    courses_117 = [_course(12977, term_id=117)]
    repo = FakePlannerRepo(
        terms=terms,
        courses={116: courses_116, 117: courses_117},
    )
    scope = AuditScope(engine="classic", term_query="2025-2026")
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 2
    assert {s.course_id for s in plan.steps} == {12900, 12977}

async def test_build_course_query_delegates_to_search_courses():
    """A course name is resolved through Canvas course search within the term."""
    courses = [_course(12977)]
    repo = FakePlannerRepo(
        search_courses_result=courses,
        courses_by_id={12977: _course(12977)},
    )
    scope = AuditScope(engine="classic", term_id=117, course_query="Moral")
    plan = await AuditPlanner(repo).build(scope)

    assert len(repo.search_courses_calls) == 1
    assert repo.search_courses_calls[0] == ("Moral", 117)
    assert len(plan.steps) == 1
    assert plan.steps[0].course_id == 12977

async def test_build_course_query_without_term_raises_value_error():
    """A course name without a term is rejected with ValueError."""
    repo = FakePlannerRepo()
    scope = AuditScope(engine="classic", course_query="Moral")
    with pytest.raises(ValueError, match="term_id"):
        await AuditPlanner(repo).build(scope)

async def test_build_quiz_query_resolves_locally():
    """A quiz title is matched against the course's quiz list, not a Canvas search."""
    quizzes = [_quiz(48379), _quiz(48380)]
    repo = FakePlannerRepo(quizzes={12977: quizzes})
    scope = AuditScope(engine="classic", course_id=12977, quiz_query="Quiz 48")
    plan = await AuditPlanner(repo).build(scope)

    # Both quizzes match "Quiz 48" — two QUIZ steps
    assert len(plan.steps) == 2
    assert all(s.kind == StepKind.QUIZ for s in plan.steps)
    assert {s.quiz_id for s in plan.steps} == {48379, 48380}

async def test_build_user_query_single_match_builds_user_plan():
    """Single user match → normal single-user enrollment traversal."""
    user = _user(5961, "Testerson, Patrick")
    enrollments = [_enrollment(5961, 12977)]
    repo = FakePlannerRepo(
        search_users_result=[user],
        enrollments={5961: enrollments},
    )
    scope = AuditScope(engine="classic", user_query="Testerson")
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 1
    assert plan.steps[0].kind == StepKind.USER
    assert plan.steps[0].user_id == 5961

async def test_build_user_query_no_matches_raises_resolve_error():
    """A user search with no matches raises ResolveError."""
    repo = FakePlannerRepo(search_users_result=[])
    scope = AuditScope(engine="classic", user_query="Zzzznotaname")
    with pytest.raises(ResolveError):
        await AuditPlanner(repo).build(scope)

# ---------------------------------------------------------------------------
# Multi-user deduplication
# ---------------------------------------------------------------------------

async def test_multi_user_deduplicates_shared_courses():
    """
    3 users all enrolled in course 12977, plus each has 1 unique course.
    Result should be 4 unique course steps, not 3×3=9.
    """
    users = [_user(1, "A"), _user(2, "B"), _user(3, "C")]
    enrollments = {
        1: [_enrollment(1, 12977), _enrollment(1, 12978)],
        2: [_enrollment(2, 12977), _enrollment(2, 12979)],
        3: [_enrollment(3, 12977), _enrollment(3, 12980)],
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
    )
    scope = AuditScope(engine="classic", user_query="Test")
    plan = await AuditPlanner(repo).build(scope)

    # 4 unique courses: 12977, 12978, 12979, 12980
    assert len(plan.steps) == 4
    assert {s.course_id for s in plan.steps} == {12977, 12978, 12979, 12980}

async def test_multi_user_step_carries_correct_user_ids_set():
    """The shared course step should contain all users enrolled in it."""
    users = [_user(1, "A"), _user(2, "B"), _user(3, "C")]
    enrollments = {
        1: [_enrollment(1, 12977)],
        2: [_enrollment(2, 12977)],
        3: [_enrollment(3, 12977)],
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
    )
    scope = AuditScope(engine="classic", user_query="Test")
    plan = await AuditPlanner(repo).build(scope)

    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.user_ids == frozenset({1, 2, 3})
    assert step.user_id is None  # single user_id not set for multi-user steps

async def test_multi_user_each_unique_course_has_correct_user():
    """Each user's unique course step should have only that user's ID."""
    users = [_user(1, "A"), _user(2, "B")]
    enrollments = {
        1: [_enrollment(1, 12977)],  # unique to user 1
        2: [_enrollment(2, 12978)],  # unique to user 2
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
    )
    scope = AuditScope(engine="classic", user_query="Test")
    plan = await AuditPlanner(repo).build(scope)

    by_course = {s.course_id: s for s in plan.steps}
    assert by_course[12977].user_ids == frozenset({1})
    assert by_course[12978].user_ids == frozenset({2})

async def test_multi_user_no_enrollments_returns_empty_plan():
    """Several matched users with no enrollments produce an empty plan."""
    users = [_user(1, "A"), _user(2, "B")]
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments={},
    )
    scope = AuditScope(engine="classic", user_query="Test")
    plan = await AuditPlanner(repo).build(scope)
    assert plan.steps == []

async def test_multi_user_enrollment_fetches_are_concurrent():
    """All users' enrollments are fetched (one list_enrollments call per user)."""
    users = [_user(i, f"User {i}") for i in range(5)]
    enrollments = {i: [_enrollment(i, 12977 + i)] for i in range(5)}
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
    )
    scope = AuditScope(engine="classic", user_query="User")
    await AuditPlanner(repo).build(scope)

    # Exactly one list_enrollments call per user
    called_user_ids = {call[0] for call in repo.list_enrollments_calls}
    assert called_user_ids == {0, 1, 2, 3, 4}

# ---------------------------------------------------------------------------
# Regression: course_id must survive multi-user fan-out
#
# A course_query resolves before a user_query (see _resolve_and_build's
# term → course → quiz → user ordering), so by the time a user_query
# reaches _build_multi_user_plan, scope.course_id may already be set.
# If the matched user query resolves to more than one Canvas account
# user, every one of that user's enrollments for the term — not just
# the requested course — must not leak into the plan.
# ---------------------------------------------------------------------------

async def test_multi_user_with_course_scope_filters_to_that_course():
    """
    Two users both named "Carson" match the search. One is enrolled in
    the requested course (12977); the other is only enrolled in an
    unrelated course (99999). The plan must contain only course 12977.
    """
    users = [_user(1, "Carson A"), _user(2, "Carson B")]
    enrollments = {
        1: [_enrollment(1, 12977)],   # the requested course
        2: [_enrollment(2, 99999)],   # a different course entirely
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
        courses_by_id={12977: _course(12977)},
    )
    scope = AuditScope(engine="classic", course_id=12977, user_query="Carson")
    plan = await AuditPlanner(repo).build(scope)

    assert {s.course_id for s in plan.steps} == {12977}
    assert plan.steps[0].user_ids == frozenset({1})

async def test_multi_user_with_course_scope_excludes_other_enrollments_of_same_user():
    """
    A single matched user enrolled in both the requested course and an
    unrelated one — only the requested course should appear.
    """
    users = [_user(1, "Carson A"), _user(2, "Carson B")]
    enrollments = {
        1: [_enrollment(1, 12977), _enrollment(1, 55555)],
        2: [_enrollment(2, 12977)],
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
        courses_by_id={12977: _course(12977)},
    )
    scope = AuditScope(engine="classic", course_id=12977, user_query="Carson")
    plan = await AuditPlanner(repo).build(scope)

    assert {s.course_id for s in plan.steps} == {12977}
    assert plan.steps[0].user_ids == frozenset({1, 2})

async def test_multi_user_with_course_scope_and_no_matching_enrollments_is_empty():
    """Matched users exist, but none are enrolled in the requested course."""
    users = [_user(1, "Carson A"), _user(2, "Carson B")]
    enrollments = {
        1: [_enrollment(1, 55555)],
        2: [_enrollment(2, 66666)],
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
        courses_by_id={12977: _course(12977)},
    )
    scope = AuditScope(engine="classic", course_id=12977, user_query="Carson")
    plan = await AuditPlanner(repo).build(scope)

    assert plan.steps == []

async def test_multi_user_without_course_scope_still_spans_all_courses():
    """No course constraint given — the original multi-course behavior is unchanged."""
    users = [_user(1, "A"), _user(2, "B")]
    enrollments = {
        1: [_enrollment(1, 12977)],
        2: [_enrollment(2, 88888)],
    }
    repo = FakePlannerRepo(
        search_users_result=users,
        enrollments=enrollments,
    )
    scope = AuditScope(engine="classic", user_query="Test")  # no course_id
    plan = await AuditPlanner(repo).build(scope)

    assert {s.course_id for s in plan.steps} == {12977, 88888}

async def test_course_query_plus_multi_match_user_query_end_to_end():
    """
    The exact reported scenario: a course_query and a user_query that
    resolves to multiple matches, together in one scope. The
    course_query must resolve first and constrain the subsequent
    multi-user fan-out, not be discarded by it.
    """
    users = [_user(1, "Carson Bull"), _user(2, "Carson Other")]
    enrollments = {
        1: [_enrollment(1, 12977)],    # PHL-212-OL-C
        2: [_enrollment(2, 44444)],    # some unrelated course
    }
    repo = FakePlannerRepo(
        search_courses_result=[_course(12977, term_id=121)],
        search_users_result=users,
        enrollments=enrollments,
        courses={121: [_course(12977, term_id=121)]},
        courses_by_id={12977: _course(12977, term_id=121)},
    )
    scope = AuditScope(
        engine="classic", term_id=121,
        course_query="PHL-212-OL-C", user_query="Carson",
    )
    plan = await AuditPlanner(repo).build(scope)

    assert {s.course_id for s in plan.steps} == {12977}
    assert plan.steps[0].user_ids == frozenset({1})

# ---------------------------------------------------------------------------
# Empty scope raises ValueError
# ---------------------------------------------------------------------------

async def test_build_empty_scope_raises_value_error():
    """A scope with nothing in it is rejected with ValueError."""
    repo = FakePlannerRepo()
    scope = AuditScope(engine="classic")
    with pytest.raises(ValueError):
        await AuditPlanner(repo).build(scope)


# ---------------------------------------------------------------------------
# User + quiz searches stay on the quiz
# ---------------------------------------------------------------------------

async def test_multi_user_with_quiz_keeps_the_quiz():
    """Several students matched, plus a quiz: the step still names the quiz."""
    repo = FakePlannerRepo(
        search_users_result=[_user(1, "Carson A"), _user(2, "Carson B")],
        enrollments={1: [_enrollment(1, 12977)], 2: [_enrollment(2, 12977)]},
        courses_by_id={12977: _course(12977)},
    )
    scope = AuditScope(engine="classic", course_id=12977, quiz_id=555, user_query="Carson")
    [step] = (await AuditPlanner(repo).build(scope)).steps
    assert (step.kind, step.quiz_id, step.user_ids) == (StepKind.USER, 555, frozenset({1, 2}))


class _RecordingService:
    """Stands in for AccommodationService: records which audit ran, returns rows for users 1 and 2."""

    def __init__(self):
        self.calls = []

    def _rows(self):
        from tools.accommodations_audit.models.audit import AuditRow
        return [AuditRow(course_id=12977, quiz_id=555, user_id=u, engine="classic") for u in (1, 2)]

    async def audit_quiz(self, **kw):
        self.calls.append(("quiz", kw["quiz_id"]))
        return self._rows()

    async def audit_course(self, **kw):
        self.calls.append(("course", kw["course_id"]))
        return self._rows()


@pytest.mark.parametrize("quiz_id, expected", [(555, ("quiz", 555)), (None, ("course", 12977))])
async def test_user_step_audits_only_the_named_quiz(quiz_id, expected):
    """A USER step with a quiz audits that quiz alone (not the course), then keeps the user's rows."""
    svc = _RecordingService()
    step = AuditStep(kind=StepKind.USER, engine="classic", accommodation_types=None,
                     user_id=2, course_id=12977, quiz_id=quiz_id)
    rows = await _execute_step(step, svc, semaphore=asyncio.Semaphore(1))
    assert svc.calls == [expected]
    assert [r.user_id for r in rows] == [2]
