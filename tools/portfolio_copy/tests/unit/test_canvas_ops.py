"""
Unit tests for canvas_ops.py: the exact Canvas requests each helper sends
(paths, query params, form fields) and how it copes with odd Canvas data.
Canvas is faked with httpx.MockTransport, as in test_service.py.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.portfolio_copy import canvas_ops
from tools.portfolio_copy.exceptions import CourseCopyError

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _client(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP calls all go to the given fake handler."""
    return CanvasClient(
        base_url=BASE_URL, token=TOKEN,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _recording(response_for):
    """Wrap a request -> Response function so every request is also saved in a list for assertions."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record the request, then answer it."""
        seen.append(request)
        return response_for(request)

    return handler, seen


def _form(request: httpx.Request) -> dict[str, str]:
    """Decode a form-encoded request body into a dict."""
    return dict(httpx.QueryParams(request.content.decode()))


# ── get_courses ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_courses_asks_for_100_per_page():
    """Sub-account listing requests Canvas's maximum page size instead of its default of 10."""
    handler, seen = _recording(lambda r: httpx.Response(200, json=[]))
    await canvas_ops.get_courses(_client(handler), 213)
    assert seen[0].url.path == "/api/v1/accounts/213/courses"
    assert seen[0].url.params["per_page"] == "100"


@pytest.mark.asyncio
async def test_get_courses_follows_pagination():
    """Courses from every page are returned, not just the first page."""
    def respond(request: httpx.Request) -> httpx.Response:
        """Page 1 links to page 2; page 2 is the last."""
        if request.url.params.get("page") == "1":
            return httpx.Response(
                200, json=[{"id": 1, "name": "A", "course_code": "P-A"}],
                headers={"Link": f'<{BASE_URL}/api/v1/accounts/213/courses?page=2&per_page=100>; rel="next"'},
            )
        return httpx.Response(200, json=[{"id": 2, "name": "B", "course_code": "P-B"}])

    handler, seen = _recording(respond)
    courses = await canvas_ops.get_courses(_client(handler), 213)
    assert [c.id for c in courses] == [1, 2]
    assert all(r.url.params["per_page"] == "100" for r in seen)


@pytest.mark.asyncio
async def test_get_courses_turns_null_name_and_code_into_empty_strings():
    """Canvas can send null name/course_code; they become "" so later string transforms don't crash."""
    handler, _ = _recording(lambda r: httpx.Response(
        200, json=[{"id": 5, "name": None, "course_code": None}, {"id": 6}],
    ))
    courses = await canvas_ops.get_courses(_client(handler), 213)
    assert [(c.id, c.name, c.course_code) for c in courses] == [(5, "", ""), (6, "", "")]


@pytest.mark.asyncio
async def test_get_courses_skips_records_without_an_id():
    """A course record with no id is skipped instead of failing the whole listing."""
    handler, _ = _recording(lambda r: httpx.Response(
        200, json=[{"name": "No id"}, {"id": 7, "name": "Ok", "course_code": "P-OK"}],
    ))
    courses = await canvas_ops.get_courses(_client(handler), 213)
    assert [c.id for c in courses] == [7]


@pytest.mark.asyncio
async def test_get_courses_raises_canvas_error_on_403():
    """A permission error listing a sub-account surfaces as CanvasApiError for the service to report."""
    handler, _ = _recording(lambda r: httpx.Response(403, json={"errors": "unauthorized"}))
    with pytest.raises(CanvasApiError):
        await canvas_ops.get_courses(_client(handler), 213)


# ── find_portfolio_by_username ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_find_portfolio_searches_root_account_with_username_and_page_size():
    """The username search hits the root account with search_term and per_page=100."""
    handler, seen = _recording(lambda r: httpx.Response(
        200, json=[{"id": 1, "name": "Smith", "course_code": "P-jsmith"}],
    ))
    await canvas_ops.find_portfolio_by_username(_client(handler), "jsmith", root_account_id=1)
    assert seen[0].url.path == "/api/v1/accounts/1/courses"
    assert seen[0].url.params["search_term"] == "jsmith"
    assert seen[0].url.params["per_page"] == "100"


@pytest.mark.asyncio
async def test_find_portfolio_tolerates_null_course_codes_in_results():
    """A search hit with a null course_code doesn't crash the exact-match check."""
    handler, _ = _recording(lambda r: httpx.Response(200, json=[
        {"id": 1, "name": None, "course_code": None},
        {"id": 2, "name": "Smith", "course_code": "P-JSMITH"},
    ]))
    course = await canvas_ops.find_portfolio_by_username(_client(handler), "jsmith", root_account_id=1)
    assert course.id == 2


@pytest.mark.asyncio
async def test_find_portfolio_handles_unicode_username():
    """Non-ASCII usernames are sent and matched without error."""
    handler, seen = _recording(lambda r: httpx.Response(
        200, json=[{"id": 9, "name": "Muñoz", "course_code": "P-jmuñoz"}],
    ))
    course = await canvas_ops.find_portfolio_by_username(_client(handler), "jmuñoz", root_account_id=1)
    assert course.id == 9
    assert seen[0].url.params["search_term"] == "jmuñoz"


# ── create_course ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_course_posts_name_and_code_to_target_account():
    """create_course POSTs the new name and code to the destination sub-account and returns the new id."""
    handler, seen = _recording(lambda r: httpx.Response(200, json={"id": 555}))
    new_id = await canvas_ops.create_course(_client(handler), 362, "Smith Portfolio", "FA-SMITH")
    assert new_id == 555
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/api/v1/accounts/362/courses"
    assert _form(seen[0]) == {"course[name]": "Smith Portfolio", "course[course_code]": "FA-SMITH"}


@pytest.mark.asyncio
async def test_create_course_raises_when_canvas_returns_no_id():
    """A create response without an id is a CourseCopyError, not a silent success."""
    handler, _ = _recording(lambda r: httpx.Response(200, json={}))
    with pytest.raises(CourseCopyError, match="did not return an ID"):
        await canvas_ops.create_course(_client(handler), 362, "X", "FA-X")


@pytest.mark.asyncio
async def test_create_course_raises_canvas_error_on_400():
    """A rejected create surfaces as CanvasApiError without being retried."""
    handler, seen = _recording(lambda r: httpx.Response(400, json={"errors": "bad"}))
    with pytest.raises(CanvasApiError):
        await canvas_ops.create_course(_client(handler), 362, "X", "FA-X")
    assert len(seen) == 1


# ── copy_course / _poll_migration ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_copy_course_posts_course_copy_migration_into_destination():
    """copy_course starts a course_copy_importer migration on the destination, naming the source course."""
    def respond(request: httpx.Request) -> httpx.Response:
        """Accept the migration and report it completed on the first poll."""
        if request.method == "POST":
            return httpx.Response(200, json={"id": 1, "progress_url": f"{BASE_URL}/api/v1/progress/1"})
        return httpx.Response(200, json={"workflow_state": "completed"})

    handler, seen = _recording(respond)
    await canvas_ops.copy_course(_client(handler), dest_course_id=999, source_course_id=101, poll_interval=0)
    post = seen[0]
    assert post.url.path == "/api/v1/courses/999/content_migrations"
    assert _form(post) == {"migration_type": "course_copy_importer", "settings[source_course_id]": "101"}
    assert seen[1].url.path == "/api/v1/progress/1"


@pytest.mark.asyncio
async def test_poll_migration_failed_without_message_uses_placeholder():
    """A failed migration with no message still raises, with a readable placeholder."""
    handler, _ = _recording(lambda r: httpx.Response(200, json={"workflow_state": "failed"}))
    with pytest.raises(CourseCopyError, match="no message provided"):
        await canvas_ops._poll_migration(_client(handler), f"{BASE_URL}/api/v1/progress/1", 0, 10)


@pytest.mark.asyncio
async def test_poll_migration_raises_canvas_error_when_progress_check_fails():
    """A 404 on the progress URL propagates so the service can mark that copy failed."""
    handler, _ = _recording(lambda r: httpx.Response(404, json={}))
    with pytest.raises(CanvasApiError):
        await canvas_ops._poll_migration(_client(handler), f"{BASE_URL}/api/v1/progress/1", 0, 10)
