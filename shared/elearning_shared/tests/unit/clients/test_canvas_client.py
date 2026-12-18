"""Unit tests for the Canvas REST client."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio

from elearning_shared.cache import RequestCache, SqliteCache
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError, RateLimitError


BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105 — synthetic test token, not a credential


def _client_with_handler(
    handler,
    *,
    cache=None,
) -> CanvasClient:
    """Wire up a CanvasClient using httpx MockTransport."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(
        base_url=BASE_URL,
        token=TOKEN,
        cache=cache,
        http_client=http,
    )


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real backoff sleep in tests that force retry paths."""

    async def fake_sleep(_delay):
        return None

    monkeypatch.setattr(
        "elearning_shared.clients.retry.asyncio.sleep",
        fake_sleep,
    )


# ---------------------------------------------------------------------------
# Auth and basic GET
# ---------------------------------------------------------------------------

class TestAuthAndGet:
    async def test_bearer_token_sent_per_request(self):
        """Every request carries the Bearer token header."""
        seen_headers: list[dict[str, str]] = []

        def handler(request):
            seen_headers.append(dict(request.headers))
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler)
        try:
            await canvas.get_json("/api/v1/courses/1")
            assert seen_headers[0].get("authorization") == f"Bearer {TOKEN}"
        finally:
            await canvas.close()

    async def test_get_json_returns_parsed_body(self):
        """get_json returns the parsed JSON body."""
        def handler(request):
            return httpx.Response(200, json={"id": 42, "name": "Course A"})

        canvas = _client_with_handler(handler)
        try:
            result = await canvas.get_json("/api/v1/courses/42")
            assert result == {"id": 42, "name": "Course A"}
        finally:
            await canvas.close()

    async def test_relative_path_is_joined_with_base_url(self):
        """A path starting with / is joined onto the base URL."""
        seen_urls: list[str] = []

        def handler(request):
            seen_urls.append(str(request.url))
            return httpx.Response(200, json={})

        canvas = _client_with_handler(handler)
        try:
            await canvas.get_json("/api/v1/courses/1")
            assert seen_urls[0] == f"{BASE_URL}/api/v1/courses/1"
        finally:
            await canvas.close()

    async def test_absolute_url_used_as_is(self):
        """The Link header returns absolute URLs; they must not be double-prefixed."""
        seen_urls: list[str] = []

        def handler(request):
            seen_urls.append(str(request.url))
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        try:
            absolute = f"{BASE_URL}/api/v1/accounts/1/courses?page=2"
            await canvas._request("GET", absolute)
            assert seen_urls[0] == absolute
        finally:
            await canvas.close()


class TestRequestJson:
    """Generic write support (PUT/POST/DELETE) via request_json/data=."""

    async def test_put_sends_method_and_form_data(self):
        """request_json sends the given method with a form-encoded body."""
        seen: dict = {}

        def handler(request):
            seen["method"] = request.method
            seen["body"] = request.read().decode()
            return httpx.Response(200, json={"id": 1, "workflow_state": "available"})

        canvas = _client_with_handler(handler)
        try:
            result = await canvas.request_json(
                "PUT", "/api/v1/courses/1", data={"course[event]": "offer"},
            )
            assert seen["method"] == "PUT"
            assert "course%5Bevent%5D=offer" in seen["body"]
            assert result == {"id": 1, "workflow_state": "available"}
        finally:
            await canvas.close()

    async def test_returns_none_for_empty_response_body(self):
        """An empty response body (e.g. 204) returns None instead of failing to parse."""
        def handler(request):
            return httpx.Response(204, content=b"")

        canvas = _client_with_handler(handler)
        try:
            result = await canvas.request_json("DELETE", "/api/v1/courses/1")
            assert result is None
        finally:
            await canvas.close()

    async def test_get_json_delegates_to_request_json(self):
        """get_json issues a GET through the same request path as request_json."""
        # get_json is the GET convenience wrapper; both paths hit the same
        # error-mapping/retry machinery via _request.
        def handler(request):
            assert request.method == "GET"
            return httpx.Response(200, json={"ok": True})

        canvas = _client_with_handler(handler)
        try:
            assert await canvas.get_json("/api/v1/courses/1") == {"ok": True}
        finally:
            await canvas.close()

    async def test_write_error_status_maps_to_canvas_api_error(self):
        """A 4xx on a write is raised as a non-transient CanvasApiError."""
        # Canvas rejects "claim" (unpublish) on a course with submissions
        # with a 4xx — this is what apply_action_to_course's FAILED path
        # relies on, so request_json must map it the same way get_json does.
        def handler(request):
            return httpx.Response(400, json={"errors": ["course is locked"]})

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.request_json(
                    "PUT", "/api/v1/courses/1", data={"course[event]": "claim"},
                )
            assert exc_info.value.is_transient is False
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# HTTP error mapping
# ---------------------------------------------------------------------------

class TestErrorMapping:
    async def test_429_raises_rate_limit_error(self, no_sleep):
        """A 429 is raised as a transient RateLimitError with status 429."""
        def handler(request):
            return httpx.Response(429, text="slow down")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(RateLimitError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.status_code == 429
            assert exc_info.value.is_transient is True
        finally:
            await canvas.close()

    async def test_5xx_raises_transient_canvas_error(self, no_sleep):
        """A 5xx is raised as a transient CanvasApiError, not a RateLimitError."""
        def handler(request):
            return httpx.Response(502, text="bad gateway")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.status_code == 502
            assert exc_info.value.is_transient is True
            assert not isinstance(exc_info.value, RateLimitError)
        finally:
            await canvas.close()

    async def test_4xx_raises_permanent_canvas_error(self):
        """A 404 is raised as a non-transient CanvasApiError."""
        def handler(request):
            return httpx.Response(404, text="not found")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.status_code == 404
            assert exc_info.value.is_transient is False
        finally:
            await canvas.close()

    async def test_403_with_zero_remaining_quota_is_rate_limit(self, no_sleep):
        """Canvas's older rate-limit pattern: 403 + X-Rate-Limit-Remaining: 0."""
        def handler(request):
            return httpx.Response(
                403, text="rate limit exceeded",
                headers={"X-Rate-Limit-Remaining": "0"},
            )

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(RateLimitError):
                await canvas.get_json("/api/v1/courses/1")
        finally:
            await canvas.close()

    async def test_403_with_rate_limit_text_is_rate_limit(self, no_sleep):
        """A 403 whose body mentions a rate limit is treated as a rate limit."""
        def handler(request):
            return httpx.Response(403, text="You have been rate limited.")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(RateLimitError):
                await canvas.get_json("/api/v1/courses/1")
        finally:
            await canvas.close()

    async def test_genuine_permission_403_is_not_retried(self):
        """A plain 403 with no rate-limit signal is a real permission error."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(403, text="user not authorized to perform that action")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.status_code == 403
            assert exc_info.value.is_transient is False
            assert calls == 1  # never retried
        finally:
            await canvas.close()

    async def test_403_with_positive_remaining_quota_is_not_rate_limited(self):
        """A 403 with quota remaining is a real permission error, not a rate limit."""
        def handler(request):
            return httpx.Response(
                403, text="not authorized",
                headers={"X-Rate-Limit-Remaining": "42"},
            )

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.is_transient is False
        finally:
            await canvas.close()

    async def test_error_counter_increments_on_failure(self, no_sleep):
        """A failed request bumps error_count."""
        def handler(request):
            return httpx.Response(404)

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError):
                await canvas.get_json("/api/v1/courses/1")
            assert canvas.error_count == 1
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# Retry behavior integrated with the client
# ---------------------------------------------------------------------------

class TestRetryIntegration:
    async def test_retries_on_transient_5xx(self, no_sleep):
        """A 503 is retried until Canvas succeeds."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls < 3:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler)
        try:
            result = await canvas.get_json("/api/v1/courses/1")
            assert result == {"id": 1}
            assert calls == 3
        finally:
            await canvas.close()

    async def test_retries_on_429(self, no_sleep):
        """A 429 is retried."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429)
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler)
        try:
            await canvas.get_json("/api/v1/courses/1")
            assert calls == 2
        finally:
            await canvas.close()

    async def test_does_not_retry_on_404(self, no_sleep):
        """A 404 is not retried."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(404)

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError):
                await canvas.get_json("/api/v1/courses/1")
            assert calls == 1
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# Counters
# ---------------------------------------------------------------------------

class TestCounters:
    async def test_request_count_increments(self):
        """Each call adds one to request_count."""
        def handler(request):
            return httpx.Response(200, json={})

        canvas = _client_with_handler(handler)
        try:
            await canvas.get_json("/a")
            await canvas.get_json("/b")
            assert canvas.request_count == 2
        finally:
            await canvas.close()

    async def test_request_count_only_counts_outer_calls(self, no_sleep):
        """One logical request that retries three times is still one request."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls < 3:
                return httpx.Response(503)
            return httpx.Response(200, json={})

        canvas = _client_with_handler(handler)
        try:
            await canvas.get_json("/a")
            assert canvas.request_count == 1
            assert calls == 3
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# Pagination via Link headers
# ---------------------------------------------------------------------------

class TestPagination:
    async def test_yields_items_from_single_page(self):
        """A single page's items are all yielded."""
        def handler(request):
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}])

        canvas = _client_with_handler(handler)
        try:
            items = [x async for x in canvas.paginate("/api/v1/courses")]
            assert items == [{"id": 1}, {"id": 2}]
        finally:
            await canvas.close()

    async def test_follows_next_link_across_pages(self):
        """Items from page 2 follow page 1 when Canvas signals a next page."""
        page_calls: list[str] = []

        def handler(request):
            path = request.url.path
            query = str(request.url.query.decode() if request.url.query else "")
            page_calls.append(f"{path}?{query}")

            if "page=2" in query:
                return httpx.Response(200, json=[{"id": 3}])

            return httpx.Response(
                200,
                json=[{"id": 1}, {"id": 2}],
                headers={
                    "Link": (
                        f'<{BASE_URL}/api/v1/courses?page=2>; rel="next", '
                        f'<{BASE_URL}/api/v1/courses?page=2>; rel="last"'
                    ),
                },
            )

        canvas = _client_with_handler(handler)
        try:
            items = [x async for x in canvas.paginate("/api/v1/courses")]
            assert items == [{"id": 1}, {"id": 2}, {"id": 3}]
            assert len(page_calls) == 2
        finally:
            await canvas.close()

    async def test_stops_when_no_next_link(self):
        """Pagination stops when the Link header has no next link."""
        def handler(request):
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={
                    "Link": f'<{BASE_URL}/api/v1/courses?page=1>; rel="first"',
                },
            )

        canvas = _client_with_handler(handler)
        try:
            items = [x async for x in canvas.paginate("/api/v1/courses")]
            assert items == [{"id": 1}]
        finally:
            await canvas.close()

    async def test_get_paginated_json_materialises_all_pages(self):
        """get_paginated_json returns every page's items as one list."""
        def handler(request):
            query = str(request.url.query.decode() if request.url.query else "")
            if "page=2" in query:
                return httpx.Response(200, json=[{"id": 3}])
            return httpx.Response(
                200,
                json=[{"id": 1}, {"id": 2}],
                headers={
                    "Link": f'<{BASE_URL}/api/v1/courses?page=2>; rel="next"',
                },
            )

        canvas = _client_with_handler(handler)
        try:
            items = await canvas.get_paginated_json("/api/v1/courses")
            assert items == [{"id": 1}, {"id": 2}, {"id": 3}]
            assert isinstance(items, list)
        finally:
            await canvas.close()

    async def test_wrapped_dict_response_is_unwrapped(self):
        """GET /accounts/:id/terms wraps its array as {"enrollment_terms": [...]}."""
        def handler(request):
            return httpx.Response(200, json={
                "enrollment_terms": [{"id": 1, "name": "Fall 2026"}],
            })

        canvas = _client_with_handler(handler)
        try:
            items = [x async for x in canvas.paginate("/api/v1/accounts/1/terms")]
            assert items == [{"id": 1, "name": "Fall 2026"}]
        finally:
            await canvas.close()

    async def test_wrapped_dict_with_multiple_list_keys_raises(self):
        """A page that is a dict with several lists is rejected rather than guessed at."""
        def handler(request):
            return httpx.Response(200, json={"a": [1], "b": [2]})

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError, match="2 list-valued keys"):
                async for _ in canvas.paginate("/api/v1/weird"):
                    pass
        finally:
            await canvas.close()

    async def test_wrapped_dict_with_no_list_keys_raises(self):
        """A page that is a dict with no list is rejected."""
        def handler(request):
            return httpx.Response(200, json={"id": 1, "name": "not a list"})

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError, match="0 list-valued keys"):
                async for _ in canvas.paginate("/api/v1/weird"):
                    pass
        finally:
            await canvas.close()

    async def test_non_list_non_dict_response_raises(self):
        """A page that is neither a list nor a dict is rejected."""
        def handler(request):
            return httpx.Response(200, json="just a string")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError, match="str"):
                async for _ in canvas.paginate("/api/v1/weird"):
                    pass
        finally:
            await canvas.close()

    async def test_get_paginated_json_also_unwraps(self):
        """The convenience wrapper inherits the same normalization."""
        def handler(request):
            return httpx.Response(200, json={"enrollment_terms": [{"id": 5}]})

        canvas = _client_with_handler(handler)
        try:
            items = await canvas.get_paginated_json("/api/v1/accounts/1/terms")
            assert items == [{"id": 5}]
        finally:
            await canvas.close()

    async def test_asks_for_100_per_page_by_default(self):
        """REST endpoints get per_page=100 unless the caller chose a size; other APIs get none."""
        seen: list[str] = []

        def handler(request):
            seen.append(request.url.query.decode() if request.url.query else "")
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        try:
            [x async for x in canvas.paginate("/api/v1/courses/1/quizzes")]
            [x async for x in canvas.paginate("/api/v1/courses/1/users", params={"per_page": 50})]
            [x async for x in canvas.paginate("/api/quiz/v1/courses/1/quizzes/2/items")]
        finally:
            await canvas.close()
        assert "per_page=100" in seen[0]
        assert "per_page=50" in seen[1] and "per_page=100" not in seen[1]
        assert "per_page" not in seen[2]

    async def test_offset_pagination_ignores_broken_link_next(self):
        """
        Regression test for a real Canvas bug: on a large filtered result
        set, GET /accounts/:id/courses has been observed to emit a broken
        Link.next on a later page — filter params dropped, per_page reset
        to a small default. paginate() must not follow that URL; it must
        keep resending the original params with its own page counter.
        """
        seen_queries: list[str] = []

        def handler(request):
            query = str(request.url.query.decode() if request.url.query else "")
            seen_queries.append(query)
            if "page=2" in query:
                # Confirms our own reissue kept the original filters and
                # per_page, rather than following Canvas's broken next-URL
                # (which would have dropped enrollment_term_id and reset
                # per_page to 10).
                assert "enrollment_term_id=42" in query
                assert "per_page=100" in query
                return httpx.Response(200, json=[{"id": 3}])
            return httpx.Response(
                200,
                json=[{"id": 1}, {"id": 2}],
                headers={
                    # Broken next-link: drops enrollment_term_id, resets per_page to 10.
                    "Link": f'<{BASE_URL}/api/v1/accounts/1/courses?page=2&per_page=10>; rel="next"',
                },
            )

        canvas = _client_with_handler(handler)
        try:
            items = [
                x async for x in canvas.paginate(
                    "/api/v1/accounts/1/courses",
                    params={"enrollment_term_id": 42, "per_page": 100},
                )
            ]
            assert items == [{"id": 1}, {"id": 2}, {"id": 3}]
        finally:
            await canvas.close()

    async def test_switches_to_bookmark_pagination_when_detected(self):
        """
        Some heavy endpoints (e.g. /courses/:id/enrollments) use bookmark
        pagination and reject a manually-incremented page=N after page 1.
        Once a bookmark-shaped Link.next is seen, paginate() must follow
        Canvas's URL verbatim instead of driving its own page counter.
        """
        calls: list[str] = []

        def handler(request):
            calls.append(str(request.url))
            if "bookmark" in str(request.url):
                return httpx.Response(200, json=[{"id": 2}])
            if "page=2" in str(request.url) and "bookmark" not in str(request.url):
                # A manually-incremented page=2 would 400 on a real
                # bookmark-paginated endpoint — fail the test if paginate()
                # sends this instead of following the bookmark URL.
                return httpx.Response(400, json={"errors": "Invalid page"})
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={
                    "Link": (
                        f'<{BASE_URL}/api/v1/courses/1/enrollments'
                        f'?page=bookmark:abc123>; rel="next"'
                    ),
                },
            )

        canvas = _client_with_handler(handler)
        try:
            items = [x async for x in canvas.paginate("/api/v1/courses/1/enrollments")]
            assert items == [{"id": 1}, {"id": 2}]
        finally:
            await canvas.close()

    async def test_pagination_safety_cap_stops_infinite_loop(self):
        """An endpoint that ignores `page` and returns a full page forever must not hang paginate() indefinitely."""
        def handler(request):
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={"Link": f'<{BASE_URL}/api/v1/courses?page=2>; rel="next"'},
            )

        canvas = _client_with_handler(handler)
        canvas._MAX_PAGES = 3
        try:
            items = [x async for x in canvas.paginate("/api/v1/courses")]
            assert items == [{"id": 1}, {"id": 1}, {"id": 1}]
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# Cache integration
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def sqlite_cache(tmp_path):
    """A real SqliteCache in a temp folder, closed after the test."""
    c = SqliteCache(tmp_path / "canvas.db")
    yield c
    await c.close()


class TestCacheIntegration:
    async def test_get_course_populates_persistent_cache_on_miss(self, sqlite_cache):
        """get_course fetches once and serves the second call from the persistent cache."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"id": 1, "name": "Course A"})

        canvas = _client_with_handler(handler, cache=sqlite_cache)
        try:
            first = await canvas.get_course(1)
            second = await canvas.get_course(1)
            assert first == second == {"id": 1, "name": "Course A"}
            assert calls == 1, "second call should have been served from cache"
        finally:
            await canvas.close()

    async def test_request_cache_absorbs_second_lookup(self, sqlite_cache):
        """A request cache answers a repeated lookup without touching Canvas."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler, cache=sqlite_cache)
        req_cache = RequestCache()
        try:
            await canvas.get_course(1, request_cache=req_cache)
            await canvas.get_course(1, request_cache=req_cache)
            assert calls == 1
            assert req_cache.hits == 1
        finally:
            await canvas.close()

    async def test_no_cache_falls_through_every_time(self):
        """Without a persistent cache every call goes to Canvas."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler)  # no persistent cache
        try:
            await canvas.get_course(1)
            await canvas.get_course(1)
            assert calls == 2
        finally:
            await canvas.close()

    async def test_request_cache_populated_from_persistent_hit(self, sqlite_cache):
        """A persistent-cache hit is copied into the request cache too."""
        await sqlite_cache.set("courses", 1, {"id": 1, "name": "cached"}, timedelta(hours=1))

        def handler(request):
            raise AssertionError("should not reach the API")

        canvas = _client_with_handler(handler, cache=sqlite_cache)
        req_cache = RequestCache()
        try:
            result = await canvas.get_course(1, request_cache=req_cache)
            assert result == {"id": 1, "name": "cached"}
            # The persistent hit should have populated the request cache.
            assert req_cache.get("courses", 1) == {"id": 1, "name": "cached"}
        finally:
            await canvas.close()

    async def test_get_user_uses_users_namespace(self, sqlite_cache):
        """get_user stores its result under the users namespace."""
        def handler(request):
            return httpx.Response(200, json={"id": 5, "name": "Alice"})

        canvas = _client_with_handler(handler, cache=sqlite_cache)
        try:
            await canvas.get_user(5)
        finally:
            await canvas.close()

        stats = await sqlite_cache.stats()
        assert "users" in stats
        assert stats["users"]["valid"] == 1


# ---------------------------------------------------------------------------
# stream_to_file — downloads, redirects, and where the token is sent
# ---------------------------------------------------------------------------

FILE_HOST = "https://files.example-cdn.test"


class TestStreamToFile:
    async def test_writes_body_to_destination(self, tmp_path):
        """A 200 response body is written to the destination file, creating parent folders."""
        def handler(request):
            return httpx.Response(200, content=b"imscc-bytes")

        canvas = _client_with_handler(handler)
        dest = tmp_path / "nested" / "course.imscc"
        try:
            await canvas.stream_to_file("/files/1/download", dest)
            assert dest.read_bytes() == b"imscc-bytes"
        finally:
            await canvas.close()

    async def test_sends_token_to_canvas_host(self, tmp_path):
        """A download from the Canvas server itself carries the Bearer token."""
        seen: list[str | None] = []

        def handler(request):
            seen.append(request.headers.get("authorization"))
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file(f"{BASE_URL}/files/1/download", tmp_path / "f")
            assert seen == [f"Bearer {TOKEN}"]
        finally:
            await canvas.close()

    async def test_does_not_send_token_to_other_host(self, tmp_path):
        """An absolute URL on a non-Canvas host is fetched without an Authorization header."""
        seen: list[str | None] = []

        def handler(request):
            seen.append(request.headers.get("authorization"))
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file(f"{FILE_HOST}/bucket/export.imscc?sig=abc", tmp_path / "f")
            assert seen == [None]
        finally:
            await canvas.close()

    async def test_redirect_to_file_host_drops_token(self, tmp_path):
        """Canvas -> S3-style redirect: token on the Canvas hop only, never on the file host."""
        seen: list[tuple[str, str | None]] = []

        def handler(request):
            seen.append((request.url.host, request.headers.get("authorization")))
            if request.url.host == "canvas.test":
                return httpx.Response(
                    302, headers={"Location": f"{FILE_HOST}/bucket/export.imscc?X-Amz-Signature=s"},
                )
            return httpx.Response(200, content=b"from-s3")

        canvas = _client_with_handler(handler)
        dest = tmp_path / "f"
        try:
            await canvas.stream_to_file("/files/1/download", dest)
            assert seen == [
                ("canvas.test", f"Bearer {TOKEN}"),
                ("files.example-cdn.test", None),
            ]
            assert dest.read_bytes() == b"from-s3"
        finally:
            await canvas.close()

    async def test_redirect_back_to_canvas_resends_token(self, tmp_path):
        """A relative redirect that stays on the Canvas host keeps the token."""
        seen: list[tuple[str, str | None]] = []

        def handler(request):
            seen.append((request.url.path, request.headers.get("authorization")))
            if request.url.path == "/files/1/download":
                return httpx.Response(302, headers={"Location": "/files/1/real"})
            return httpx.Response(200, content=b"ok")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file("/files/1/download", tmp_path / "f")
            assert seen == [
                ("/files/1/download", f"Bearer {TOKEN}"),
                ("/files/1/real", f"Bearer {TOKEN}"),
            ]
        finally:
            await canvas.close()

    async def test_same_host_different_scheme_gets_no_token(self, tmp_path):
        """A downgrade to plain http on the Canvas hostname is treated as a different server."""
        seen: list[str | None] = []

        def handler(request):
            seen.append(request.headers.get("authorization"))
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file("http://canvas.test/files/1/download", tmp_path / "f")
            assert seen == [None]
        finally:
            await canvas.close()

    async def test_lookalike_host_gets_no_token(self, tmp_path):
        """A host that merely starts with the Canvas hostname is not the Canvas server."""
        seen: list[str | None] = []

        def handler(request):
            seen.append(request.headers.get("authorization"))
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file("https://canvas.test.evil.example/f", tmp_path / "f")
            assert seen == [None]
        finally:
            await canvas.close()

    async def test_explicit_default_port_still_counts_as_canvas(self, tmp_path):
        """https://canvas.test:443 is the same server as https://canvas.test."""
        seen: list[str | None] = []

        def handler(request):
            seen.append(request.headers.get("authorization"))
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file("https://canvas.test:443/files/1/download", tmp_path / "f")
            assert seen == [f"Bearer {TOKEN}"]
        finally:
            await canvas.close()

    async def test_error_status_raises_without_writing_file(self, tmp_path):
        """A 404 raises CanvasApiError and leaves no destination file behind."""
        def handler(request):
            return httpx.Response(404, text="not found")

        canvas = _client_with_handler(handler)
        dest = tmp_path / "f"
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.stream_to_file("/files/1/download", dest)
            assert exc_info.value.status_code == 404
            assert exc_info.value.is_transient is False
            assert not dest.exists()
            assert canvas.error_count == 1
        finally:
            await canvas.close()

    async def test_5xx_is_marked_transient(self, tmp_path):
        """A 503 from the file host is raised as a transient error so callers may retry."""
        def handler(request):
            return httpx.Response(503)

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.stream_to_file("/files/1/download", tmp_path / "f")
            assert exc_info.value.is_transient is True
        finally:
            await canvas.close()

    async def test_error_message_omits_signed_query_string(self, tmp_path):
        """A failed file-host download doesn't echo the signed query string into the error."""
        def handler(request):
            return httpx.Response(403, text="expired")

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError) as exc_info:
                await canvas.stream_to_file(f"{FILE_HOST}/b/x.imscc?X-Amz-Signature=secret", tmp_path / "f")
            assert "secret" not in str(exc_info.value)
            assert "files.example-cdn.test/b/x.imscc" in str(exc_info.value)
        finally:
            await canvas.close()

    async def test_redirect_loop_raises(self, tmp_path):
        """An endless redirect chain stops with CanvasApiError instead of looping forever."""
        def handler(request):
            return httpx.Response(302, headers={"Location": "/files/1/download"})

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(CanvasApiError, match="Too many redirects"):
                await canvas.stream_to_file("/files/1/download", tmp_path / "f")
        finally:
            await canvas.close()

    async def test_counts_one_request_per_download(self, tmp_path):
        """A download that follows a redirect still counts as one logical request."""
        def handler(request):
            if request.url.host == "canvas.test":
                return httpx.Response(302, headers={"Location": f"{FILE_HOST}/x"})
            return httpx.Response(200, content=b"x")

        canvas = _client_with_handler(handler)
        try:
            await canvas.stream_to_file("/files/1/download", tmp_path / "f")
            assert canvas.request_count == 1
        finally:
            await canvas.close()


# ---------------------------------------------------------------------------
# Retry-After on rate limits
# ---------------------------------------------------------------------------

class TestRetryAfter:
    async def test_429_carries_numeric_retry_after(self, no_sleep):
        """A 429 with Retry-After: 7 raises RateLimitError(retry_after=7, url=...)."""
        def handler(request):
            return httpx.Response(429, headers={"Retry-After": "7"})

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(RateLimitError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.retry_after == 7.0
            assert exc_info.value.url == f"{BASE_URL}/api/v1/courses/1"
        finally:
            await canvas.close()

    async def test_429_without_header_has_no_retry_after(self, no_sleep):
        """No Retry-After header leaves retry_after as None (normal backoff applies)."""
        def handler(request):
            return httpx.Response(429)

        canvas = _client_with_handler(handler)
        try:
            with pytest.raises(RateLimitError) as exc_info:
                await canvas.get_json("/api/v1/courses/1")
            assert exc_info.value.retry_after is None
        finally:
            await canvas.close()

    async def test_retry_after_header_controls_sleep(self, monkeypatch):
        """The client's retry waits at least the server's Retry-After before trying again."""
        sleeps: list[float] = []

        async def fake_sleep(delay):
            sleeps.append(delay)

        monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429, headers={"Retry-After": "4"})
            return httpx.Response(200, json={"id": 1})

        canvas = _client_with_handler(handler)
        try:
            assert await canvas.get_json("/api/v1/courses/1") == {"id": 1}
            assert sleeps and sleeps[0] >= 4.0
        finally:
            await canvas.close()


class TestParseRetryAfter:
    def test_seconds(self):
        """A plain number of seconds is returned as a float."""
        from elearning_shared.clients.canvas_client import _parse_retry_after
        assert _parse_retry_after("12") == 12.0

    def test_http_date_in_the_past_is_zero(self):
        """An HTTP-date that has already passed means "retry now" (0 seconds)."""
        from elearning_shared.clients.canvas_client import _parse_retry_after
        assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0

    def test_http_date_in_the_future_is_positive(self):
        """An HTTP-date in the future becomes the number of seconds until then."""
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime

        from elearning_shared.clients.canvas_client import _parse_retry_after
        when = datetime.now(timezone.utc) + timedelta(seconds=120)
        assert 100 < _parse_retry_after(format_datetime(when, usegmt=True)) <= 120

    @pytest.mark.parametrize("value", [None, "", "soon", "-"])
    def test_missing_or_garbage_is_none(self, value):
        """A missing or unreadable header yields None rather than raising."""
        from elearning_shared.clients.canvas_client import _parse_retry_after
        assert _parse_retry_after(value) is None


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

class TestLifecycle:
    async def test_base_url_property_strips_trailing_slash(self):
        """base_url is the public accessor for the Canvas server, without a trailing slash."""
        canvas = CanvasClient(base_url=f"{BASE_URL}/", token=TOKEN, http_client=httpx.AsyncClient())
        assert canvas.base_url == BASE_URL
        await canvas.http_client.aclose()

    async def test_http_client_property_exposes_underlying_client(self):
        """http_client exposes the injected httpx client."""
        http = httpx.AsyncClient()
        canvas = CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)
        assert canvas.http_client is http
        await canvas.close()
        await http.aclose()

    async def test_owned_client_closed_on_close(self):
        """A client that created its own httpx client closes it on close()."""
        # No http_client injected → CanvasClient owns its own AsyncClient.
        canvas = CanvasClient(base_url=BASE_URL, token=TOKEN)
        assert not canvas._http.is_closed
        await canvas.close()
        assert canvas._http.is_closed

    async def test_injected_client_not_closed_on_close(self):
        """A borrowed httpx client is left open on close()."""
        http = httpx.AsyncClient()
        canvas = CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)
        await canvas.close()
        assert not http.is_closed
        await http.aclose()

    async def test_async_context_manager(self):
        """The client works as an async context manager."""
        def handler(request):
            return httpx.Response(200, json={"id": 1})

        transport = httpx.MockTransport(handler)
        # Owned client so we can assert it closes.
        canvas = CanvasClient(
            base_url=BASE_URL,
            token=TOKEN,
            http_client=httpx.AsyncClient(transport=transport),
        )
        async with canvas as c:
            await c.get_json("/api/v1/courses/1")
        # Injected client isn't closed, but the context manager exit runs cleanly.
