"""
CanvasRepo's use of the persistent cache, and audit_course's course lookup.

- A term's course list and single courses are cached apart, so a term ID
  equal to a course ID can't read the other's entry (and an old term list
  left under "courses" is ignored).
- Quiz lists are cached for an hour, not the shared default's day.
- audit_course, given no course, looks it up by ID (the old
  get_course(term_id=0) fallback turned every course down).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from elearning_shared.cache import SqliteCache
from tools.accommodations_audit.models.canvas import Course, Quiz
from tools.accommodations_audit.repos import canvas_repo
from tools.accommodations_audit.repos.canvas_repo import CanvasRepo
from tools.accommodations_audit.service import AccommodationService

SAME_ID = 117  # a term ID that is also a course ID


class _Client:
    """Stands in for CanvasClient: one term with two courses, and course 117 on its own."""

    def __init__(self):
        self.calls: list[str] = []

    async def get_paginated_json(self, path, *, params=None):
        """The term's course list, or a course's quiz list."""
        self.calls.append(path)
        if path.endswith("/quizzes"):
            return [{"id": 1, "title": "Quiz 1"}]
        return [
            {"id": 500, "name": "Ethics", "enrollment_term_id": SAME_ID},
            {"id": 501, "name": "Logic", "enrollment_term_id": SAME_ID},
        ]

    async def get_json(self, path, *, params=None):
        """Course 117, in term 9."""
        self.calls.append(path)
        return {"id": SAME_ID, "name": "Chemistry", "enrollment_term_id": 9}


@pytest.fixture
async def cache(tmp_path):
    """A throwaway SQLite cache."""
    store = SqliteCache(tmp_path / "cache.db")
    yield store
    await store.close()


async def test_term_list_and_course_with_the_same_id_dont_collide(cache):
    """Term 117's list and course 117 are both cached and both read back correctly."""
    repo = CanvasRepo(_Client(), account_id=1, persistent_cache=cache)
    assert [c.course_id for c in await repo.list_courses(term_id=SAME_ID, engine="classic")] == [500, 501]
    assert (await repo.get_course_by_id(SAME_ID)).name == "Chemistry"
    assert (await repo.get_course(term_id=9, course_id=SAME_ID, engine="classic")).name == "Chemistry"

    # Second round, from the cache only.
    client = _Client()
    repo = CanvasRepo(client, account_id=1, persistent_cache=cache)
    assert [c.course_id for c in await repo.list_courses(term_id=SAME_ID, engine="classic")] == [500, 501]
    assert (await repo.get_course_by_id(SAME_ID)).name == "Chemistry"
    assert client.calls == []


async def test_old_term_list_under_courses_is_ignored(cache):
    """A term list an older version cached under "courses" is skipped, and the course read live."""
    await cache.set("courses", SAME_ID, [{"id": 500, "name": "Ethics"}], timedelta(days=30))
    client = _Client()
    repo = CanvasRepo(client, account_id=1, persistent_cache=cache)
    assert (await repo.get_course_by_id(SAME_ID)).name == "Chemistry"
    assert (await repo.get_course(term_id=9, course_id=SAME_ID, engine="classic")).name == "Chemistry"
    assert client.calls == [f"/api/v1/courses/{SAME_ID}"]


async def test_quiz_lists_are_cached_for_an_hour(cache, monkeypatch):
    """The quiz list goes in the cache with QUIZ_LIST_TTL (an hour)."""
    ttls = []
    real_set = cache.set

    async def recording_set(namespace, key, value, ttl):
        """Note the TTL of each quiz-list write."""
        if namespace == "quizzes":
            ttls.append(ttl)
        await real_set(namespace, key, value, ttl)

    monkeypatch.setattr(cache, "set", recording_set)
    repo = CanvasRepo(_Client(), account_id=1, persistent_cache=cache)
    await repo.list_quizzes(course_id=500, engine="classic")
    assert ttls == [canvas_repo.QUIZ_LIST_TTL] and canvas_repo.QUIZ_LIST_TTL == timedelta(hours=1)


class _CourseByIdRepo:
    """A repo with one quiz, a get_course_by_id, and a get_course that would fail the test."""

    async def list_quizzes(self, *, course_id, engine):
        return [Quiz(course_id=course_id, quiz_id=1, engine=engine, title="Quiz 1")]

    async def get_course_by_id(self, course_id):
        return Course(course_id=course_id, name="Ethics", course_code="PHL 212",
                      sis_course_id="202610-PHL-212", enrollment_term_id=5)

    async def get_course(self, **kwargs):
        raise AssertionError("get_course(term_id=0) can't find a course; use get_course_by_id")


async def test_audit_course_looks_the_course_up_by_id():
    """With no course passed in, the rows still carry the course's details."""
    svc = AccommodationService(_CourseByIdRepo())
    seen = []

    async def audit_quiz(*, _course, **kwargs):
        """Record the course each quiz is audited with."""
        seen.append(_course)
        return []

    svc.audit_quiz = audit_quiz
    await svc.audit_course(course_id=10, engine="classic")
    assert [c.sis_course_id for c in seen] == ["202610-PHL-212"]
