"""
In-memory per-request cache for the CETL dashboard.

Prevents redundant work within a single logical unit of work — one API
request, one audit run, one batch job. A tool that resolves the same
course ID twenty times during one report generation should hit the
Canvas API once and the request cache nineteen times.

Not a persistent store — drop the instance to release the memory. Not
intended to satisfy the ``Cache`` protocol, which is async and has TTLs.
This class is deliberately smaller: sync, no expiration, no persistence.
"""

from __future__ import annotations

from typing import Any


class RequestCache:
    """
    Simple in-memory cache with the same ``(namespace, key)`` shape as
    :class:`SqliteCache`, sized for a single logical unit of work.

    Not thread-safe and not async-safe — use one instance per request,
    audit run, or batch job, and drop it when done. That constraint
    matches the intended lifetime and keeps the implementation trivial.
    """

    def __init__(self) -> None:
        """Start with an empty store and zeroed hit/miss counters."""
        self._store: dict[tuple[str, str], Any] = {}
        self.hits: int = 0
        self.misses: int = 0

    def get(self, namespace: str, key: str | int) -> Any | None:
        """Return the cached value, or None if not present."""
        entry = self._store.get((namespace, str(key)))
        if entry is None:
            self.misses += 1
            return None
        self.hits += 1
        return entry

    def set(self, namespace: str, key: str | int, value: Any) -> None:
        """Store a value under (namespace, key). Overwrites any existing entry."""
        self._store[(namespace, str(key))] = value

    def clear(self) -> None:
        """Drop all entries. Rare — usually just drop the instance instead."""
        self._store.clear()

    def __len__(self) -> int:
        """Number of entries currently stored."""
        return len(self._store)
