"""
Canvas API repository implementation.

This is the production data access layer — it implements the
``AccommodationRepo`` protocol by making live HTTP calls to the
Canvas REST API via ``CanvasClient``.

Persistent caching
------------------
An optional ``SqliteCache`` can be injected at construction. When
present, the following entity types are read from cache before hitting
Canvas, and written back on a miss:

  - Terms   (TTL: 1 year  — essentially never change)
  - Courses (TTL: 30 days — stable within a term; a term's list is kept
             apart from single courses, see _TERM_COURSES_NS)
  - Quizzes (TTL: 1 hour  — instructors add and edit them during a term)
  - Users   (TTL: 1 year  — name/SIS changes are rare)

Submissions, participants, and items are intentionally NOT cached —
they change frequently during a term and must always reflect the
current state of Canvas.

Enrollments are also not cached — enrollment status changes (drops,
late adds) and must always reflect the current state of Canvas.

API path conventions
--------------------
Classic quizzes: ``/api/v1/courses/{course_id}/quizzes/...``
New quizzes:     ``/api/quiz/v1/courses/{course_id}/quizzes/...``
  (submissions use ``/api/v1/.../assignments/{assignment_id}/submissions``)

Exceptions
----------
Domain exceptions from ``audit.exceptions`` propagate to callers.
``list_participants`` is the exception: a missing LTI ID or expired
session is treated as an empty result rather than a hard failure.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Optional

from elearning_shared.cache import SqliteCache, CANVAS_TTLS
from elearning_shared.clients.canvas_client import CanvasClient
from tools.accommodations_audit.new_quiz_client import NewQuizClient
from elearning_shared.exceptions import CanvasApiError, LtiError
from tools.accommodations_audit.models.canvas import (
    Course, Enrollment, NewQuizItem, Participant,
    Quiz, QuizAssignment, Submission, Term, User,
)
from tools.accommodations_audit.models.parsing import parse_int
from tools.accommodations_audit.repos.base import AccommodationRepo

# A term's course list. Not under the shared "courses" namespace, which
# holds single courses by course ID (here and in CanvasClient.get_course):
# a term ID equal to a course ID would read the other's entry.
_TERM_COURSES_NS = "accommodations_audit:term_courses"

# Quiz lists change during a term (a quiz made today must be audited
# today), so they're kept an hour rather than the shared default's day.
QUIZ_LIST_TTL = timedelta(hours=1)


def _cached_course(cached) -> Course | None:
    """
    A single course from the "courses" cache, or None if the entry isn't
    one (a term's course list cached there by older versions of this tool).
    """
    if not isinstance(cached, dict):
        return None
    return Course.from_api(cached)

logger = logging.getLogger(__name__)

class CanvasRepo(AccommodationRepo):
    """
    Live Canvas API implementation of AccommodationRepo.

    Parameters
    ----------
    client:
        Authenticated Canvas REST API client.
    account_id:
        Root Canvas account ID used for account-scoped endpoints.
    new_quiz_client:
        Optional LTI service client for participant data.
    persistent_cache:
        Optional persistent TTL cache for terms, courses, quizzes, and
        users. When None, every call goes directly to the Canvas API.
    """

    def __init__(
        self,
        client: CanvasClient,
        *,
        account_id: int,
        new_quiz_client: NewQuizClient | None = None,
        persistent_cache: SqliteCache | None = None,
    ) -> None:
        """Store the Canvas client, account scope, and optional caches used by every method below."""
        self.client = client
        self._account_id = account_id
        self._new_quiz_client = new_quiz_client
        self._cache = persistent_cache
        # Human-readable notes about participant lookups that failed (LTI
        # login/ID problems). list_participants still degrades to [] so one
        # bad quiz doesn't abort an audit, but callers can surface these so
        # "no rows" is never silent.
        self.lti_warnings: list[str] = []
        # Course rosters for translating New Quiz participants; per run only.
        self._students_by_course: dict[int, dict[int, list[str]]] = {}
        # One read per course, shared by quizzes audited at the same time.
        self._student_enrollments: dict[int, asyncio.Task] = {}

    # ------------------------------------------------------------------
    # Terms  (cached by account_id, TTL 1 year)
    # ------------------------------------------------------------------

    async def list_terms(self) -> list[Term]:
        """
        Fetch all enrollment terms for this account.

        Cached by account_id with a 1-year TTL. Terms are essentially
        immutable in Canvas — created once per semester, never renamed.
        """
        cache_key = f"account:{self._account_id}:terms"

        if self._cache is not None:
            cached = await self._cache.get("terms", cache_key)
            if cached is not None:
                return Term.list_from_api(cached)

        raw_list = await self.client.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/terms"
        )
        terms = Term.list_from_api(raw_list)

        if self._cache is not None:
            await self._cache.set("terms", cache_key, raw_list, CANVAS_TTLS["terms"])

        logger.debug("list_terms: fetched %d terms from Canvas", len(terms))
        return terms

    # ------------------------------------------------------------------
    # Users  (cached by user_id, TTL 1 year)
    # ------------------------------------------------------------------

    async def get_user(self, user_id: int) -> User | None:
        """
        Fetch a single user's profile by user ID.

        Cached by ``user_id`` with a 1-year TTL. Uses
        ``/api/v1/users/{user_id}/profile`` which returns ``sortable_name``
        and ``sis_user_id``.

        Returns None if the user cannot be found or parsed.
        """
        if self._cache is not None:
            cached = await self._cache.get("users", user_id)
            if cached is not None:
                return User.from_api(cached)

        try:
            payload = await self.client.get_json(
                f"/api/v1/users/{user_id}/profile"
            )
        except Exception as exc:
            logger.warning(
                "get_user: failed to fetch user_id=%d: %s", user_id, exc
            )
            return None

        user = User.from_api(payload)
        if user is None:
            return None

        if self._cache is not None:
            await self._cache.set("users", user_id, payload, CANVAS_TTLS["users"])

        return user

    # ------------------------------------------------------------------
    # Enrollments  (not cached — enrollment status changes frequently)
    # ------------------------------------------------------------------

    async def list_enrollments(
        self,
        user_id: int,
        *,
        term_id: int | None = None,
    ) -> list[Enrollment]:
        """
        Fetch all active course enrollments for a user.

        Not cached — enrollment status changes when students drop or add
        courses and must always reflect the current state of Canvas.

        Parameters
        ----------
        user_id:
            Canvas user ID to look up enrollments for.
        term_id:
            Optional enrollment term ID. When provided, the Canvas API
            filters results server-side to that term, avoiding the need
            to page through all historical enrollments.

        Returns
        -------
        list[Enrollment]
            Active student enrollments only (``enrollment_state=active``).
            Inactive, invited, and rejected enrollments are excluded so
            that user-scoped audits only cover courses the student is
            currently attending.
        """
        params: dict = {"type[]": "StudentEnrollment", "state[]": "active"}
        if term_id is not None:
            params["enrollment_term_id"] = term_id

        payload = await self.client.get_paginated_json(
            f"/api/v1/users/{user_id}/enrollments",
            params=params,
        )

        enrollments = Enrollment.list_from_api(payload)
        logger.debug(
            "list_enrollments: user_id=%d term_id=%s → %d active enrollment(s)",
            user_id,
            term_id,
            len(enrollments),
        )
        return enrollments

    async def list_course_students(self, *, course_id: int) -> dict[int, list[str]]:
        """
        Every student enrolled in the course (any state Canvas returns by
        default), as Canvas user ID -> [name, short name].

        Read once per course per run (kept on this repo instance, not in the
        persistent cache, since rosters change).
        """
        if course_id in self._students_by_course:
            return self._students_by_course[course_id]
        payload = await self._course_student_enrollments(course_id)
        students: dict[int, list[str]] = {}
        for e in payload:
            uid = e.get("user_id")
            user = e.get("user") or {}
            if uid is None:
                continue
            names = students.setdefault(int(uid), [])
            for n in (user.get("name"), user.get("short_name")):
                if n and n not in names:
                    names.append(n)
        self._students_by_course[course_id] = students
        return students

    async def list_student_sections(self, *, course_id: int) -> dict[int, frozenset[int]]:
        """
        Every student in the course, as Canvas user ID -> the IDs of the
        sections they are enrolled in (a student can be in more than one).

        Shares one enrollments read per course per run with
        ``list_course_students``.
        """
        sections: dict[int, set[int]] = {}
        for e in await self._course_student_enrollments(course_id):
            uid = parse_int(e.get("user_id"))
            sid = parse_int(e.get("course_section_id"))
            if uid is None or sid is None:
                continue
            sections.setdefault(uid, set()).add(sid)
        return {uid: frozenset(s) for uid, s in sections.items()}

    async def _course_student_enrollments(self, course_id: int) -> list[dict]:
        """
        The course's student enrollments (raw), read once per course per run.

        Quizzes in a course are audited concurrently, so the read is kept
        as a task the callers share: the second caller waits for the first
        one's request instead of sending its own. Shielded, so one caller
        being cancelled doesn't cancel it for the others; a failed read is
        forgotten so a later caller can try again.
        """
        task = self._student_enrollments.get(course_id)
        if task is None:
            task = asyncio.ensure_future(self.client.get_paginated_json(
                f"/api/v1/courses/{course_id}/enrollments",
                params={"type[]": "StudentEnrollment", "per_page": 100},
            ))
            self._student_enrollments[course_id] = task
        try:
            return await asyncio.shield(task)
        except Exception:
            if self._student_enrollments.get(course_id) is task:
                del self._student_enrollments[course_id]
            raise

    # ------------------------------------------------------------------
    # Participants  (not cached — changes frequently)
    # ------------------------------------------------------------------

    async def list_participants(
        self, *, course_id: int, quiz_id: int, engine: str
    ) -> list[Participant]:
        """
        Fetch all participants for a new-engine quiz.

        Not cached — participant data changes when accommodations are
        updated and must always be current.
        """
        if engine != "new":
            return []
        if self._new_quiz_client is None:
            msg = (
                f"New quiz {quiz_id} (course {course_id}): New Quiz LTI access is "
                "not configured, so its extra time and Moderate-page attempts could not be read."
            )
            if msg not in self.lti_warnings:
                self.lti_warnings.append(msg)
            return []

        try:
            payload = await self._new_quiz_client.list_participants(
                canvas_assignment_id=quiz_id,
                course_id=course_id,
            )
        except (LtiError, CanvasApiError) as exc:
            # LtiError: login/token/LTI-ID problems. CanvasApiError: any other
            # HTTP error from the New Quiz service (404, 5xx or 429 after the
            # client's retries). Either way only this quiz is affected, so skip
            # it with a warning rather than failing the whole job.
            logger.warning(
                "list_participants: LTI error for quiz_id=%d: %s", quiz_id, exc,
            )
            self.lti_warnings.append(
                f"New quiz {quiz_id} (course {course_id}): couldn't read participants "
                f"from the New Quiz LTI service ({exc})."
            )
            return []

        return Participant.list_from_api(
            course_id=course_id,
            quiz_id=quiz_id,
            engine=engine,
            payload=payload,
        )

    async def get_participant(
        self, *, course_id: int, quiz_id: int, user_id: int, engine: str
    ) -> Optional[Participant]:
        """Fetch a single participant by scanning the full list."""
        participants = await self.list_participants(
            course_id=course_id, quiz_id=quiz_id, engine=engine
        )
        for participant in participants:
            if participant.user_id == user_id:
                return participant
        return None

    # ------------------------------------------------------------------
    # Submissions  (not cached — changes frequently)
    # ------------------------------------------------------------------

    async def list_submissions(
        self, *, course_id: int, quiz_id: int, engine: str
    ) -> list[Submission]:
        """
        Fetch all submissions for a quiz.

        Not cached — submission data changes as students complete quizzes.
        """
        if engine == "new":
            path = (
                f"/api/v1/courses/{course_id}/assignments/{quiz_id}/submissions"
            )
        else:
            path = f"/api/v1/courses/{course_id}/quizzes/{quiz_id}/submissions"

        payload = await self.client.get_paginated_json(path)
        return Submission.list_from_api(
            course_id=course_id,
            quiz_id=quiz_id,
            engine=engine,
            payload=payload,
        )

    async def get_submission(
        self, *, course_id: int, quiz_id: int, user_id: int, engine: str
    ) -> Optional[Submission]:
        """Fetch a single submission by scanning the full list."""
        submissions = await self.list_submissions(
            course_id=course_id, quiz_id=quiz_id, engine=engine
        )
        for submission in submissions:
            if submission.user_id == user_id:
                return submission
        return None
        

    # ------------------------------------------------------------------
    # Items  (not cached — quiz content may change)
    # ------------------------------------------------------------------

    async def list_items(
        self, *, course_id: int, quiz_id: int, engine: str
    ) -> list[NewQuizItem]:
        """
        Fetch all items for a new-engine quiz.

        Not cached — spell-check settings may be updated by instructors.
        """
        if engine != "new":
            return []

        payload = await self.client.get_paginated_json(
            f"/api/quiz/v1/courses/{course_id}/quizzes/{quiz_id}/items"
        )
        return NewQuizItem.list_from_api(
            course_id=course_id,
            quiz_id=quiz_id,
            engine=engine,
            payload=payload,
        )

    # ------------------------------------------------------------------
    # Quiz assignments + overrides  (not cached — extensions change often)
    # ------------------------------------------------------------------

    async def list_quiz_assignments(self, *, course_id: int) -> list[QuizAssignment]:
        """
        Fetch the course's quiz assignments (both engines) with their overrides.

        One call per course: ``GET /api/v1/courses/:id/assignments
        ?include[]=overrides``. Non-quiz assignments are dropped while
        parsing. Not cached: instructors add extensions throughout a term.

        ``override_assignment_dates=false`` is essential: by default Canvas
        replaces the assignment's top-level dates with dates taken from its
        overrides (live data: a quiz due Sep 8 for everyone came back due
        Dec 5, the date of a two-student extension). Those top-level dates
        are what every override is compared with, so without the flag most
        extensions look like "same as everyone" and are dropped.
        """
        payload = await self.client.get_paginated_json(
            f"/api/v1/courses/{course_id}/assignments",
            params={
                "include[]": "overrides",
                "override_assignment_dates": "false",
                "per_page": 100,
            },
        )
        return QuizAssignment.list_from_api(course_id, payload)

    # ------------------------------------------------------------------
    # Quizzes  (cached by course_id:engine, TTL 1 hour)
    # ------------------------------------------------------------------

    async def list_quizzes(self, *, course_id: int, engine: str) -> list[Quiz]:
        """
        Fetch all quizzes in a course for the given engine.

        Cached by ``(course_id, engine)`` for ``QUIZ_LIST_TTL`` (an hour).
        """
        cache_key = f"{course_id}:{engine}"

        if self._cache is not None:
            cached = await self._cache.get("quizzes", cache_key)
            if cached is not None:
                return Quiz.list_from_api(
                    engine=engine,
                    payload=cached,
                    course_id=course_id,
                    course_id_by_quiz={},
                )

        if engine == "new":
            path = f"/api/quiz/v1/courses/{course_id}/quizzes"
        else:
            path = f"/api/v1/courses/{course_id}/quizzes"

        payload = await self.client.get_paginated_json(path)
        quizzes = Quiz.list_from_api(
            engine=engine,
            payload=payload,
            course_id=course_id,
            course_id_by_quiz={},
        )

        if self._cache is not None:
            await self._cache.set("quizzes", cache_key, payload, QUIZ_LIST_TTL)

        return quizzes

    async def get_quiz(
        self, *, course_id: int, quiz_id: int, engine: str
    ) -> Optional[Quiz]:
        """Fetch a single quiz by scanning the cached/fetched list."""
        quizzes = await self.list_quizzes(course_id=course_id, engine=engine)
        for quiz in quizzes:
            if quiz.quiz_id == quiz_id:
                return quiz
        return None

    # ------------------------------------------------------------------
    # Courses  (cached by term_id, TTL 30 days)
    # ------------------------------------------------------------------

    async def list_courses(self, *, term_id: int, engine: str) -> list[Course]:
        """
        Fetch all courses for a term under this account.

        Cached by ``term_id`` with a 30-day TTL, in its own namespace.
        """
        if self._cache is not None:
            cached = await self._cache.get(_TERM_COURSES_NS, term_id)
            if isinstance(cached, list):
                return Course.list_from_api(cached, term_id=term_id)

        payload = await self.client.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={"enrollment_term_id": term_id},
        )
        courses = Course.list_from_api(payload, term_id=term_id)

        if self._cache is not None:
            await self._cache.set(_TERM_COURSES_NS, term_id, payload, CANVAS_TTLS["courses"])

        return courses

    async def get_course(
        self, *, term_id: int, course_id: int, engine: str
    ) -> Optional[Course]:
        """
        Fetch a single course, checking the cache before hitting Canvas.
        """
        if self._cache is not None:
            course = _cached_course(await self._cache.get("courses", course_id))
            if course is not None and course.enrollment_term_id == term_id:
                return course

        payload = await self.client.get_json(f"/api/v1/courses/{course_id}")
        course = Course.from_api(payload)
        if course is None:
            return None
        if course.enrollment_term_id != term_id:
            return None

        if self._cache is not None:
            await self._cache.set("courses", course_id, payload, CANVAS_TTLS["courses"])

        return course

    # ------------------------------------------------------------------
    # Search  (not cached — search results reflect live Canvas state)
    # ------------------------------------------------------------------

    async def search_courses(
        self, query: str, *, term_id: int
    ) -> list[Course]:
        """
        Search courses in this account by name, code, or SIS course ID.

        Delegates to the Canvas account-level course search endpoint:
        ``GET /api/v1/accounts/:id/courses?search_term=&enrollment_term_id=``

        Canvas matches against course name, course code, and SIS course ID.
        Not cached — search results must reflect current Canvas state.

        Parameters
        ----------
        query:
            Search string. Canvas handles partial matching server-side.
        term_id:
            Scopes the search to a single enrollment term. Required to
            keep result sets manageable and avoid account-wide scans.
        """
        payload = await self.client.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses",
            params={
                "search_term": query,
                "enrollment_term_id": term_id,
            },
        )
        courses = Course.list_from_api(payload, term_id=term_id)
        logger.debug(
            "search_courses: %r (term=%d) → %d result(s)",
            query, term_id, len(courses),
        )
        return courses

    async def search_users(self, query: str) -> list[User]:
        """
        Search users in this account by name, login, email, or SIS user ID.

        Delegates to the Canvas account-level user search endpoint:
        ``GET /api/v1/accounts/:id/users?search_term=``

        Canvas matches against display name, sortable name, login ID,
        email, and SIS user ID. Not cached — search results must reflect
        current Canvas state and may change between runs.

        Parameters
        ----------
        query:
            Search string. Works for partial names and exact SIS IDs.
        """
        payload = await self.client.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/users",
            params={"search_term": query},
        )
        users = [User.from_api(u) for u in payload if isinstance(u, dict)]
        users = [u for u in users if u is not None]
        logger.debug(
            "search_users: %r → %d result(s)", query, len(users),
        )
        return users

    async def get_course_by_id(self, course_id: int) -> Course | None:
        """
        Fetch a single course by ID without term validation.

        Used when the caller knows the course_id but not the term_id —
        for example, when resolving course metadata from an enrollment.

        Checks the persistent cache first (courses are cached by course_id
        in get_course, so this will usually be a hit after the first
        term audit). Only falls back to the Canvas API on a cache miss.

        Returns None if the course cannot be found or parsed.
        """
        if self._cache is not None:
            course = _cached_course(await self._cache.get("courses", course_id))
            if course is not None:
                return course

        try:
            payload = await self.client.get_json(f"/api/v1/courses/{course_id}")
        except Exception as exc:
            logger.warning(
                "get_course_by_id: failed to fetch course_id=%d: %s",
                course_id, exc,
            )
            return None

        course = Course.from_api(payload)
        if course is None:
            return None

        if self._cache is not None:
            await self._cache.set("courses", course_id, payload, CANVAS_TTLS["courses"])

        return course