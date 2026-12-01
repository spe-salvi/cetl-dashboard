"""Unit tests for canvas_ops: the exact Canvas requests this tool sends, and how it reads Canvas's replies."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.portfolio_provisioning import canvas_ops
from tools.portfolio_provisioning.exceptions import CourseCreationError, EnrollmentError

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _recording_client(response_json, status=200):
    """Build a CanvasClient whose every request returns `response_json`, plus the list it records requests into."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record the request and answer with the canned response."""
        seen.append(request)
        return httpx.Response(status, json=response_json)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http), seen


def _form(request: httpx.Request) -> dict[str, str]:
    """Decode a request's url-encoded form body into a flat dict."""
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


class TestGetSubAccountTree:
    async def test_requests_recursive_tree_with_max_page_size(self):
        """The tree is fetched recursively from the given root with per_page=100."""
        canvas, seen = _recording_client([{"id": 5, "name": "History", "parent_account_id": 212}])
        tree = await canvas_ops.get_sub_account_tree(canvas, 212)
        assert seen[0].url.path == "/api/v1/accounts/212/sub_accounts"
        assert seen[0].url.params["recursive"] == "true"
        assert seen[0].url.params["per_page"] == "100"
        assert tree[0].id == 5 and tree[0].parent_account_id == 212

    async def test_null_sub_account_name_becomes_blank(self):
        """A sub-account Canvas returns with a null name is kept with an empty name instead of None."""
        canvas, _ = _recording_client([{"id": 9, "name": None}])
        tree = await canvas_ops.get_sub_account_tree(canvas, 212)
        assert tree[0].name == ""
        assert tree[0].parent_account_id is None


class TestSearchUsers:
    async def test_searches_given_account_with_max_page_size(self):
        """User search hits /accounts/:id/users with the search term and per_page=100."""
        canvas, seen = _recording_client([])
        await canvas_ops.search_users(canvas, 1, "Ault")
        assert seen[0].url.path == "/api/v1/accounts/1/users"
        assert seen[0].url.params["search_term"] == "Ault"
        assert seen[0].url.params["per_page"] == "100"

    async def test_maps_fields_and_tolerates_null_name(self):
        """Each user row becomes a UserCandidate; a null name becomes an empty string."""
        canvas, _ = _recording_client([
            {"id": 7, "name": None, "email": "a@x.edu", "login_id": "AAult", "sis_user_id": "S7"},
        ])
        [user] = await canvas_ops.search_users(canvas, 1, "ault")
        assert (user.id, user.name, user.email, user.login_id, user.sis_user_id) == (7, "", "a@x.edu", "AAult", "S7")


class TestGetUser:
    async def test_uses_global_users_endpoint(self):
        """A single user is fetched from /users/:id, not an account-scoped path."""
        canvas, seen = _recording_client({"id": 42, "name": "Anna Ault", "login_id": "AAult"})
        user = await canvas_ops.get_user(canvas, 42)
        assert seen[0].url.path == "/api/v1/users/42"
        assert user.login_id == "AAult"

    async def test_missing_user_raises_canvas_error(self):
        """A 404 for an unknown user ID surfaces as a non-transient CanvasApiError."""
        canvas, _ = _recording_client({"errors": "not found"}, status=404)
        with pytest.raises(CanvasApiError) as exc_info:
            await canvas_ops.get_user(canvas, 42)
        assert exc_info.value.status_code == 404


class TestCreateCourse:
    async def test_posts_course_into_sub_account_with_sis_id_equal_to_code(self):
        """The course is POSTed to the chosen sub-account with name, code and sis_course_id = code."""
        canvas, seen = _recording_client({"id": 999})
        course_id = await canvas_ops.create_course(canvas, sub_account_id=5, name="Anna Ault's Portfolio", course_code="P-aault")
        assert course_id == 999
        assert seen[0].method == "POST"
        assert seen[0].url.path == "/api/v1/accounts/5/courses"
        assert _form(seen[0]) == {
            "course[name]": "Anna Ault's Portfolio",
            "course[course_code]": "P-aault",
            "course[sis_course_id]": "P-aault",
        }

    async def test_reply_without_id_raises_course_creation_error(self):
        """A 200 reply with no course ID is treated as a failed create, not a success."""
        canvas, _ = _recording_client({})
        with pytest.raises(CourseCreationError, match="P-aault"):
            await canvas_ops.create_course(canvas, sub_account_id=5, name="n", course_code="P-aault")

    async def test_duplicate_sis_id_rejection_raises_canvas_error(self):
        """Canvas refusing a duplicate SIS ID (400) is raised, so the caller can report the row as failed."""
        canvas, _ = _recording_client({"errors": {"sis_source_id": [{"message": "is already in use"}]}}, status=400)
        with pytest.raises(CanvasApiError, match="already in use"):
            await canvas_ops.create_course(canvas, sub_account_id=5, name="n", course_code="P-aault")


class TestEnrollUser:
    async def test_posts_active_teacher_enrollment(self):
        """Enrollment defaults to an active TeacherEnrollment (no invitation step)."""
        canvas, seen = _recording_client({"id": 5000})
        enrollment_id = await canvas_ops.enroll_user(canvas, course_id=999, user_id=42)
        assert enrollment_id == 5000
        assert seen[0].url.path == "/api/v1/courses/999/enrollments"
        assert _form(seen[0]) == {
            "enrollment[user_id]": "42",
            "enrollment[type]": "TeacherEnrollment",
            "enrollment[enrollment_state]": "active",
        }

    async def test_reply_without_id_raises_enrollment_error(self):
        """A reply with no enrollment ID is treated as a failed enrollment."""
        canvas, _ = _recording_client({})
        with pytest.raises(EnrollmentError):
            await canvas_ops.enroll_user(canvas, course_id=999, user_id=42)
