"""
Cache protocol and TTL defaults for the CETL dashboard.

Every cache implementation used by tools satisfies the ``Cache`` protocol,
so consumer code can be written against a single abstract interface and the
backing store can be swapped (SQLite → Postgres → whatever the campus DB
turns out to be) without touching the tool.

Namespaces
----------
Namespaces are free-form strings. Canvas entities have their TTL defaults
listed in ``CANVAS_TTLS`` and are shared across every tool — a course
cached under ``"courses"`` by one tool is a hit for every other tool.
Tool-derived data should be namespaced with the tool's slug to prevent
collisions, e.g. ``"portfolio_provisioning:approved_users"``.

Import example::

    from elearning_shared.cache import SqliteCache, CANVAS_TTLS

    await cache.set("courses", course_id, course, CANVAS_TTLS["courses"])
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Protocol, TypedDict


class NamespaceStats(TypedDict):
    """Per-namespace counts returned by ``Cache.stats()``."""

    total: int
    valid: int
    expired: int


# Default TTLs for Canvas entities. Callers pass these into ``set()``
# rather than the cache holding the policy itself.
CANVAS_TTLS: dict[str, timedelta] = {
    "terms": timedelta(days=365),
    "courses": timedelta(days=30),
    "users": timedelta(days=365),
    "quizzes": timedelta(days=1),
    "assignments": timedelta(days=1),
    "external_tools": timedelta(days=7),
    "sub_accounts": timedelta(days=30),
}


class Cache(Protocol):
    """
    The interface every persistent cache in the dashboard satisfies.

    Implementations are async so that a slow backing store can never
    block the event loop. The current in-memory ``RequestCache`` has
    the same shape but is synchronous — it is intentionally NOT declared
    as satisfying this protocol, since its methods are non-awaitable.
    """

    hits: int
    misses: int

    async def get(self, namespace: str, key: str | int) -> Any | None:
        """
        Return the cached value, or None if the entry is missing or expired.

        Note: storing ``None`` as a value is ambiguous — a subsequent
        ``get`` cannot distinguish it from a miss. Tools should not rely
        on ``None`` as a stored value.
        """
        ...

    async def set(
        self,
        namespace: str,
        key: str | int,
        value: Any,
        ttl: timedelta,
    ) -> None:
        """
        Store a JSON-serializable value under (namespace, key) with the given TTL.

        Raises ``ValueError`` if the value cannot be JSON-serialized.
        """
        ...

    async def invalidate(self, namespace: str) -> int:
        """
        Mark every entry in a namespace as expired.

        Returns the number of rows affected. Entries remain on disk until
        overwritten — this is a "soft" invalidation, not a delete.
        """
        ...

    async def stats(self) -> dict[str, NamespaceStats]:
        """Return per-namespace counts of total, valid, and expired entries."""
        ...

    async def close(self) -> None:
        """Release any underlying resources. Idempotent."""
        ...
