"""
Canvas operations for portfolio_provisioning, built on the shared
``elearning_shared.clients.canvas_client.CanvasClient`` (httpx-based)
rather than the reference's own standalone aiohttp ``CanvasClient``.

Covers the five capabilities this tool needs that no other tool's
service layer already provides: get_sub_account_tree, search_users,
get_user, create_course (account-template version — no
content_migration needed), and enroll_user.
"""

from __future__ import annotations

import logging

from elearning_shared.clients.canvas_client import CanvasClient

from tools.portfolio_provisioning.exceptions import CourseCreationError, EnrollmentError
from tools.portfolio_provisioning.models import SubAccount, UserCandidate

logger = logging.getLogger(__name__)

# Canvas defaults to 10 items per page; ask for its maximum so a large
# sub-account tree or a common surname takes as few requests as possible.
_PER_PAGE = 100


def _user_from_row(row: dict) -> UserCandidate:
    """Turn one Canvas user JSON object into a UserCandidate, treating a null name as blank."""
    return UserCandidate(
        id=row["id"],
        name=row.get("name") or "",
        email=row.get("email"),
        login_id=row.get("login_id"),
        sis_user_id=row.get("sis_user_id"),
    )


async def get_sub_account_tree(canvas: CanvasClient, root_account_id: int) -> list[SubAccount]:
    """
    Fetch the entire sub-account tree beneath root_account_id in one
    logical call, via GET /accounts/:id/sub_accounts with
    recursive=true (Canvas walks the tree server-side; this only
    follows pagination, not manual recursion).
    """
    logger.debug("Fetching sub-account tree under account %d", root_account_id)
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{root_account_id}/sub_accounts",
        params={"recursive": "true", "per_page": _PER_PAGE},
    )
    tree = [
        SubAccount(
            id=row["id"],
            name=row.get("name") or "",
            parent_account_id=row.get("parent_account_id"),
        )
        for row in rows
    ]
    logger.debug("Fetched %d sub-accounts under account %d", len(tree), root_account_id)
    return tree


async def search_users(canvas: CanvasClient, account_id: int, term: str) -> list[UserCandidate]:
    """
    Search an account for users matching `term` (name, SIS ID, login
    ID, or email — Canvas's search_term param matches across all of
    these server-side).
    """
    logger.debug("Searching users in account %d for '%s'", account_id, term)
    rows = await canvas.get_paginated_json(
        f"/api/v1/accounts/{account_id}/users",
        params={"search_term": term, "per_page": _PER_PAGE},
    )
    candidates = [_user_from_row(row) for row in rows]
    logger.debug("Found %d user(s) for '%s'", len(candidates), term)
    return candidates


async def get_user(canvas: CanvasClient, user_id: int) -> UserCandidate:
    """
    Fetch one user's full record by ID: GET /users/:id — the GLOBAL
    users endpoint, not account-scoped. Canvas has no
    /accounts/:account_id/users/:id route for showing a single user's
    details (only for listing/searching many). Permission is resolved
    from the caller's admin role, not from an account prefix in the
    URL, so no account_id is needed here.

    Used when a request carries a user_id_override — e.g. a PM picked
    a candidate from an earlier disambiguation round — so the
    resulting UserCandidate has a real login_id/email/sis_user_id
    instead of the blanks a stub built from just the ID would have.
    login_id in particular feeds course_code(), which needs the real
    one.
    """
    logger.debug("Fetching user %d", user_id)
    row = await canvas.get_json(f"/api/v1/users/{user_id}")
    return _user_from_row(row)


async def create_course(canvas: CanvasClient, sub_account_id: int, name: str, course_code: str) -> int:
    """
    Create a new course in the given sub-account and return its ID. No
    explicit content-migration copy is needed here — the sub-account's
    Course Template setting auto-applies to new courses created within
    it.

    Sets sis_course_id to the same value as course_code (e.g.
    'P-wnewton' for both) — matches the existing convention on courses
    already in the portfolio account. If a course with that SIS ID
    already exists, Canvas rejects the create and this surfaces as a
    normal CanvasApiError (visible in the row's error/report, not
    swallowed) — most likely meaning the professor already has a
    portfolio course.
    """
    logger.debug("Creating course '%s' in account %d", course_code, sub_account_id)
    data = {
        "course[name]": name,
        "course[course_code]": course_code,
        "course[sis_course_id]": course_code,
    }
    result = await canvas.request_json(
        "POST", f"/api/v1/accounts/{sub_account_id}/courses", data=data,
    )
    course_id = (result or {}).get("id")
    if not course_id:
        raise CourseCreationError(f"Canvas did not return an ID for new course '{course_code}'")
    logger.debug("Created course %d (%s)", course_id, course_code)
    return course_id


async def enroll_user(
    canvas: CanvasClient,
    course_id: int,
    user_id: int,
    enrollment_type: str = "TeacherEnrollment",
    enrollment_state: str = "active",
) -> int:
    """
    Enroll a user in a course and return the enrollment ID. Defaults to
    an active TeacherEnrollment (no invitation-accept step) — this is
    admin-provisioned access, not self-enroll.
    """
    logger.debug(
        "Enrolling user %d in course %d as %s (%s)",
        user_id, course_id, enrollment_type, enrollment_state,
    )
    data = {
        "enrollment[user_id]": user_id,
        "enrollment[type]": enrollment_type,
        "enrollment[enrollment_state]": enrollment_state,
    }
    result = await canvas.request_json(
        "POST", f"/api/v1/courses/{course_id}/enrollments", data=data,
    )
    enrollment_id = (result or {}).get("id")
    if not enrollment_id:
        raise EnrollmentError(
            f"Canvas did not return an enrollment ID for user {user_id} in course {course_id}"
        )
    logger.debug("Enrolled user %d as enrollment %d", user_id, enrollment_id)
    return enrollment_id
