"""
Canvas REST API client for the CETL dashboard.

One class, ``CanvasClient``, wraps httpx with:

- Bearer-token authentication set per request (so a shared ``AsyncClient``
  can be used across tools without leaking headers)
- Full-jitter exponential-backoff retry on 429, 5xx, and transport errors
  (honoring a 429's ``Retry-After`` header when Canvas sends one)
- Automatic pagination via Canvas Link headers
- Streaming file downloads (``stream_to_file``) that follow redirects and
  only ever send the token to the Canvas host itself
- HTTP status → exception mapping (429 → ``RateLimitError``,
  5xx → ``CanvasApiError(is_transient=True)``, other 4xx →
  ``CanvasApiError(is_transient=False)``)
- Two-tier cache lookup: request → persistent → API
- Simple counters (``request_count``, ``error_count``) for the metrics module

Cache
-----
The client takes an optional ``Cache`` (persistent) and each domain method
takes an optional ``RequestCache`` (per-call). Passing neither is fine —
every call goes straight to Canvas.

The two-tier order for a domain method like ``get_course``:

    request_cache → persistent cache → Canvas API

On the way back from a miss, both caches are populated. Raw HTTP methods
(``get_json``, ``paginate``) do not cache; only domain methods do.

Injectable httpx client
-----------------------
Pass ``http_client`` to share one connection pool across all tools in the
FastAPI process — the client will not close it. Pass nothing and the
client owns and closes its own httpx.AsyncClient.

Usage
-----
::

    from elearning_shared.cache import SqliteCache, RequestCache
    from elearning_shared.clients.canvas_client import CanvasClient

    cache = SqliteCache("cache.db")
    async with CanvasClient(
        base_url="https://canvas.example.edu",
        token="…",
        cache=cache,
    ) as canvas:
        req_cache = RequestCache()
        course = await canvas.get_course(12345, request_cache=req_cache)
        async for c in canvas.list_courses_in_term(account_id=1, term_id=42):
            ...
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from elearning_shared import demo
from elearning_shared.cache import CANVAS_TTLS, Cache, RequestCache
from elearning_shared.clients.retry import retryable
from elearning_shared.exceptions import CanvasApiError, RateLimitError

logger = logging.getLogger(__name__)


_DEFAULT_TIMEOUT = 30.0
_DEFAULT_PER_PAGE = 100

# How many redirects stream_to_file will follow before giving up. Canvas
# file downloads normally take one or two hops (Canvas -> file host).
_MAX_DOWNLOAD_REDIRECTS = 5

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    """
    Reduce a URL to its (scheme, host, port) "origin", filling in the
    default port, so two spellings of the same server compare equal.
    Used to decide whether a URL is on the Canvas server.
    """
    scheme = url.scheme.lower()
    return scheme, url.host.lower(), url.port or _DEFAULT_PORTS.get(scheme)


def _redact_query(url: httpx.URL) -> str:
    """
    Return the URL without its query string, for error messages. File
    hosts put signed, short-lived credentials in the query, which should
    not end up in job errors or logs.
    """
    return str(url.copy_with(query=None))


def _parse_retry_after(value: str | None) -> float | None:
    """
    Turn a ``Retry-After`` header into a number of seconds to wait.

    The header can be a plain number of seconds or an HTTP date. Returns
    None when it is missing or can't be read, so callers fall back to
    their normal backoff.
    """
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(seconds, 0.0)


def _is_rate_limited_403(response: httpx.Response) -> bool:
    """
    Distinguish Canvas's older 403-flavored rate limit from a genuine
    permission-denied 403. Checks, in order: the remaining-quota header
    (present and <= 0), then the response body for Canvas's rate-limit
    wording. A plain permission-denied 403 has neither and is correctly
    left alone.
    """
    remaining = response.headers.get("X-Rate-Limit-Remaining")
    if remaining is not None:
        try:
            if float(remaining) <= 0:
                return True
        except ValueError:
            pass
    return "rate limit" in response.text.lower()


class CanvasClient:
    """Canvas REST API primitive."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        cache: Cache | None = None,
        http_client: httpx.AsyncClient | None = None,
        request_timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        """Store the server, token and optional cache, and borrow ``http_client`` if given (otherwise create and own one)."""
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._cache = cache
        self._request_timeout = request_timeout

        # If the caller supplied an httpx client we borrow it and leave
        # it open on close(). Otherwise we own and manage our own.
        self._owned_client = http_client is None
        if http_client is None and demo.is_demo():
            http_client = demo.http_client()   # DEMO_MODE: answered by the fake Canvas
        self._http = http_client or httpx.AsyncClient()

        self.request_count: int = 0
        self.error_count: int = 0

    @property
    def base_url(self) -> str:
        """
        The Canvas server this client talks to, without a trailing slash
        (e.g. ``https://canvas.example.edu``). Tools use it to build links
        to Canvas pages that the API doesn't return.
        """
        return self._base_url

    @property
    def http_client(self) -> httpx.AsyncClient:
        """
        The underlying httpx client, exposed for callers that need to
        hand the same connection pool to a sibling client (e.g.
        ``NewQuizClient``) rather than opening a second one.
        """
        return self._http

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Close the underlying httpx client, if we own it."""
        if self._owned_client:
            await self._http.aclose()

    async def __aenter__(self) -> CanvasClient:
        """Return the client itself so it can be used in ``async with``."""
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        """Close the client (and its httpx client, if owned) when the ``async with`` block ends."""
        await self.close()

    # ------------------------------------------------------------------
    # HTTP layer
    # ------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Count requests, delegate to the retryable inner method."""
        self.request_count += 1
        try:
            return await self._request_with_retry(method, url, params=params, data=data)
        except Exception:
            self.error_count += 1
            raise

    @retryable(
        max_attempts=5,
        base_delay=1.0,
        max_delay=30.0,
        retry_on=(httpx.TransportError,),
    )
    async def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """
        Perform an HTTP request with retry and error mapping.

        ``url`` may be absolute (as returned by the Link header on
        paginated responses) or a path starting with ``/`` (concatenated
        with the base URL). ``data`` is sent as an url-encoded form body
        (Canvas's own convention for write endpoints, e.g.
        ``course[event]=offer``) — never used for GET.
        """
        full_url = url if url.startswith("http") else f"{self._base_url}{url}"
        headers = {"Authorization": f"Bearer {self._token}"}

        response = await self._http.request(
            method,
            full_url,
            params=params,
            data=data,
            headers=headers,
            timeout=self._request_timeout,
        )

        if response.status_code == 429:
            raise RateLimitError(
                f"Canvas rate limit exceeded on {method} {full_url}",
                retry_after=_parse_retry_after(response.headers.get("Retry-After")),
                url=full_url,
            )
        if response.status_code == 403 and _is_rate_limited_403(response):
            # Canvas has historically used a plain 403 (not 429) for rate
            # limiting, distinguishable from a genuine permission-denied
            # 403 by the remaining-quota header or the response body
            # text. A real permission error falls through to the
            # generic 4xx branch below and is correctly not retried.
            raise RateLimitError(
                f"Canvas rate limit exceeded (403) on {method} {full_url}",
                retry_after=_parse_retry_after(response.headers.get("Retry-After")),
                url=full_url,
            )
        if 500 <= response.status_code < 600:
            raise CanvasApiError(
                f"Canvas server error {response.status_code} "
                f"on {method} {full_url}",
                status_code=response.status_code,
                is_transient=True,
            )
        if response.status_code >= 400:
            raise CanvasApiError(
                f"Canvas API error {response.status_code} "
                f"on {method} {full_url}: {response.text[:200]}",
                status_code=response.status_code,
                is_transient=False,
            )

        return response

    async def get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Single GET returning parsed JSON. No caching."""
        response = await self._request("GET", path, params=params)
        return response.json()

    async def stream_to_file(self, url: str, destination: Path) -> None:
        """
        Stream a GET response body straight to a local file, without
        buffering it in memory.

        Escape hatch for large binary downloads (e.g. a Canvas content
        export attachment) that ``get_json``/``request_json`` — which
        fully read the response body into memory — are unsuitable for.
        ``url`` may be absolute or a path starting with ``/``, resolved
        against the base URL exactly like ``_request_with_retry``. Not
        wrapped in the retry decorator: a failure partway through a
        stream should surface immediately rather than silently retrying
        onto a truncated file — callers that need retry-on-transport-error
        for a fresh attempt should call this again themselves.

        Redirects are followed here, one hop at a time, because Canvas
        file downloads usually bounce to a separate file host (often a
        signed S3 URL). The Bearer token is sent **only** to URLs on the
        Canvas server itself (same scheme, host and port as
        ``base_url``); any other host gets no Authorization header, so
        the token never leaks to a third party.

        Raises ``CanvasApiError`` on a non-2xx response or too many
        redirects (before any bytes are written to ``destination``).
        """
        start = httpx.URL(url if url.startswith("http") else f"{self._base_url}{url}")
        current = start
        destination.parent.mkdir(parents=True, exist_ok=True)

        self.request_count += 1
        try:
            for _ in range(_MAX_DOWNLOAD_REDIRECTS + 1):
                async with self._http.stream(
                    "GET",
                    current,
                    headers=self._auth_headers_for(current),
                    timeout=self._request_timeout,
                    follow_redirects=False,
                ) as response:
                    if response.is_redirect:
                        current = current.join(response.headers["Location"])
                        continue
                    if response.status_code >= 400:
                        raise CanvasApiError(
                            f"Canvas API error {response.status_code} "
                            f"on GET {_redact_query(current)}",
                            status_code=response.status_code,
                            is_transient=500 <= response.status_code < 600,
                        )
                    with destination.open("wb") as f:
                        async for chunk in response.aiter_bytes():
                            f.write(chunk)
                    return
            raise CanvasApiError(
                f"Too many redirects (more than {_MAX_DOWNLOAD_REDIRECTS}) "
                f"downloading {_redact_query(start)}"
            )
        except Exception:
            self.error_count += 1
            raise

    def _is_canvas_url(self, url: httpx.URL) -> bool:
        """True when ``url`` points at the configured Canvas server (scheme, host and port all match)."""
        return _origin(url) == _origin(httpx.URL(self._base_url))

    def _auth_headers_for(self, url: httpx.URL) -> dict[str, str]:
        """
        The headers to send with a download request: the Bearer token for
        the Canvas server, nothing for any other host. Called by
        ``stream_to_file`` on every hop of a redirect chain.
        """
        if self._is_canvas_url(url):
            return {"Authorization": f"Bearer {self._token}"}
        return {}

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        """
        Single request of any HTTP method, returning parsed JSON. No caching.

        The generic entry point for write operations (PUT/POST/DELETE) —
        ``get_json`` remains the convenience wrapper for the common GET
        case. ``data`` is sent as an url-encoded form body, matching
        Canvas's own convention for write endpoints (e.g.
        ``{"course[event]": "offer"}``).
        """
        response = await self._request(method, path, params=params, data=data)
        if not response.content:
            return None
        return response.json()

    # Safety cap on the number of pages paginate() will fetch, guarding
    # against an endpoint that never signals the end of a collection (e.g.
    # one that ignores `page` and returns a full page forever). A class
    # attribute so tests can shrink it rather than waiting out 1000 pages.
    _MAX_PAGES: int = 1000

    async def paginate(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Yield items from a paginated Canvas endpoint.

        Most Canvas list endpoints return a bare JSON array per page.
        Some (notably ``GET /accounts/:id/terms``, which wraps its array
        as ``{"enrollment_terms": [...]}``) return a single-key object
        instead. Both shapes are normalised here: a dict response with
        exactly one list-valued key has that list unwrapped
        automatically. A dict that doesn't match this shape raises
        ``CanvasApiError`` rather than silently iterating something
        wrong — that failure mode (yielding dict keys as if they were
        items) produces confusing downstream errors far from its cause.

        Canvas has two pagination flavors, and blindly following the
        Link header's ``next`` URL is not safe for both of them:

        **Offset pagination** — ``?page=N&per_page=M``. Used by most
        account- and course-scoped list endpoints, including
        ``GET /accounts/:id/courses``. This endpoint has been observed
        (at scale, with large filtered result sets) to emit a *broken*
        Link.next on a later page: the original filter params are
        dropped and ``per_page`` is silently reset to a small default.
        Following that URL verbatim silently truncates the result set
        from that page on — everything after it disappears without
        error. To guard against this, offset-style pagination here does
        NOT follow Link.next: it drives its own page counter and
        reissues the *original* ``params`` (with an incrementing
        ``page``) on every request instead.

        **Bookmark pagination** — ``?page=bookmark:<opaque_token>``.
        Used by some heavier endpoints (e.g. ``/courses/:id/enrollments``).
        These endpoints REJECT a manual ``page=N`` after page 1 with a
        400 error demanding the caller follow next-links. When the first
        response's Link.next is bookmark-shaped, pagination switches
        modes and follows Canvas's URL verbatim for every subsequent
        page in this call.

        **Page size** — Canvas REST endpoints (``/api/v1/``) return 10
        items a page unless asked for more, so ``per_page=100`` (Canvas's
        usual maximum; larger values are clamped) is added when the caller
        didn't pass one. Other APIs on the same host, such as the New
        Quizzes API (``/api/quiz/v1/``), are left as they are.

        Does not cache — callers who want cached items should call the
        matching ``get_<entity>`` method per item, or cache manually.
        """
        base_params = dict(params or {})
        if "/api/v1/" in path and "per_page" not in base_params:
            base_params["per_page"] = _DEFAULT_PER_PAGE
        page_num = 1
        following_bookmark = False
        next_url: str | None = None

        for _ in range(self._MAX_PAGES):
            if following_bookmark:
                response = await self._request("GET", next_url, params=None)
            else:
                response = await self._request(
                    "GET", path, params={**base_params, "page": page_num}
                )

            for item in self._unwrap_page(response, path):
                yield item

            raw_next = self._next_page_url(response)
            if not raw_next:
                return

            if following_bookmark:
                next_url = raw_next
            elif "bookmark" in raw_next.lower():
                following_bookmark = True
                next_url = raw_next
            else:
                page_num += 1
        else:
            logger.warning(
                "Pagination hit the safety cap of %d pages for %s. "
                "Data may be truncated — investigate.",
                self._MAX_PAGES, path,
            )

    @staticmethod
    def _unwrap_page(response: httpx.Response, path: str) -> list[Any]:
        """Normalize a page's JSON into a list, unwrapping single-key envelope dicts."""
        data = response.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            list_valued = {k: v for k, v in data.items() if isinstance(v, list)}
            if len(list_valued) == 1:
                return next(iter(list_valued.values()))
            raise CanvasApiError(
                f"Unexpected paginated response shape from {path}: "
                f"a dict with {len(list_valued)} list-valued keys "
                f"(expected exactly 1). Keys: {list(data.keys())}"
            )
        raise CanvasApiError(
            f"Unexpected paginated response shape from {path}: {type(data).__name__}"
        )

    async def get_paginated_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch all pages of a paginated Canvas endpoint, materialised as a list.

        Convenience for callers who need the full result in memory anyway
        — most of the audit repos, which produce Excel reports over the
        whole result set. For streaming (large result sets, early termination),
        use ``paginate`` instead.
        """
        return [item async for item in self.paginate(path, params=params)]

    @staticmethod
    def _next_page_url(response: httpx.Response) -> str | None:
        """Extract the next-page URL from Canvas's Link header, if any."""
        link_header = response.headers.get("link") or response.headers.get("Link")
        if not link_header:
            return None

        for part in link_header.split(","):
            segments = [s.strip() for s in part.split(";")]
            if len(segments) < 2:
                continue
            url_seg = segments[0].strip("<>")
            if any(s == 'rel="next"' for s in segments[1:]):
                return url_seg
        return None

    # ------------------------------------------------------------------
    # Cache orchestration
    # ------------------------------------------------------------------

    async def _cached_get(
        self,
        namespace: str,
        key: str | int,
        ttl: timedelta,
        fetcher: Callable[[], Awaitable[dict[str, Any]]],
        request_cache: RequestCache | None,
    ) -> dict[str, Any]:
        """Two-tier cache lookup: request → persistent → fetcher."""
        # 1. Request cache
        if request_cache is not None:
            hit = request_cache.get(namespace, key)
            if hit is not None:
                return hit

        # 2. Persistent cache
        if self._cache is not None:
            hit = await self._cache.get(namespace, key)
            if hit is not None:
                if request_cache is not None:
                    request_cache.set(namespace, key, hit)
                return hit

        # 3. Live fetch, populate both caches on the way back
        value = await fetcher()

        if self._cache is not None:
            await self._cache.set(namespace, key, value, ttl)
        if request_cache is not None:
            request_cache.set(namespace, key, value)

        return value

    # ------------------------------------------------------------------
    # Domain methods
    # ------------------------------------------------------------------

    async def get_course(
        self,
        course_id: int,
        *,
        request_cache: RequestCache | None = None,
    ) -> dict[str, Any]:
        """Fetch a course by ID, checking caches first."""
        return await self._cached_get(
            "courses",
            course_id,
            CANVAS_TTLS["courses"],
            lambda: self.get_json(f"/api/v1/courses/{course_id}"),
            request_cache,
        )

    async def get_user(
        self,
        user_id: int,
        *,
        request_cache: RequestCache | None = None,
    ) -> dict[str, Any]:
        """Fetch a user by ID, checking caches first."""
        return await self._cached_get(
            "users",
            user_id,
            CANVAS_TTLS["users"],
            lambda: self.get_json(f"/api/v1/users/{user_id}"),
            request_cache,
        )

    async def list_courses_in_term(
        self,
        account_id: int,
        term_id: int,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield all courses in a term. Does not cache the individual courses."""
        async for course in self.paginate(
            f"/api/v1/accounts/{account_id}/courses",
            params={"enrollment_term_id": term_id, "per_page": _DEFAULT_PER_PAGE},
        ):
            yield course
