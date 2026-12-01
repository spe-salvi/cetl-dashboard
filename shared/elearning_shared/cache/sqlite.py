"""
SQLite-backed persistent cache for the CETL dashboard.

A single long-lived aiosqlite connection is opened on first use and reused
for the process lifetime. WAL mode is enabled for better read concurrency,
and the schema is applied idempotently on open — so the database file can
be created from scratch or reused across restarts without ceremony.

Concurrency
-----------
aiosqlite serializes SQL operations through a background thread, so
concurrent async callers on the same connection are safe. An internal
init lock ensures the connection is only opened once even under a burst
of concurrent first-time calls.

Lifecycle
---------
The cache lives for the process. In the FastAPI app, open it in the
lifespan startup handler and ``close()`` it on shutdown — or use the
async context manager for scripts::

    async with SqliteCache("cache.db") as cache:
        await cache.set("courses", 42, {"name": "A"}, timedelta(days=30))

Values are JSON-encoded. Attempts to store a value that can't be JSON-
serialized raise ``ValueError`` at ``set`` time.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from elearning_shared.cache.protocol import NamespaceStats

logger = logging.getLogger(__name__)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    namespace   TEXT NOT NULL,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    cached_at   REAL NOT NULL,
    expires_at  REAL NOT NULL,
    PRIMARY KEY (namespace, key)
)
"""

# WAL gives concurrent reads while a write is in flight; NORMAL sync is
# durable enough for cache data and much faster than FULL; busy_timeout
# lets writers wait up to 5s for a lock instead of failing immediately.
_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
)


class SqliteCache:
    """Persistent async cache backed by SQLite via aiosqlite."""

    def __init__(self, path: str | Path) -> None:
        """Remember the database path; the connection opens lazily on first use."""
        self._path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._init_lock = asyncio.Lock()
        self.hits: int = 0
        self.misses: int = 0

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def _connect(self) -> aiosqlite.Connection:
        """Return the shared connection, opening it on first call."""
        if self._conn is not None:
            return self._conn

        async with self._init_lock:
            # Double-checked: another task may have opened while we waited.
            if self._conn is not None:
                return self._conn

            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self._path)
            for pragma in _PRAGMAS:
                await conn.execute(pragma)
            await conn.execute(_SCHEMA)
            await conn.commit()

            self._conn = conn
            logger.info("SqliteCache opened at %s", self._path)
            return conn

    async def close(self) -> None:
        """Close the underlying connection. Safe to call multiple times."""
        if self._conn is None:
            return
        await self._conn.close()
        self._conn = None
        logger.info("SqliteCache closed at %s", self._path)

    async def __aenter__(self) -> SqliteCache:
        """Open the connection on entering an ``async with`` block."""
        await self._connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        """Close the connection when the ``async with`` block ends."""
        await self.close()

    # ------------------------------------------------------------------
    # Protocol operations
    # ------------------------------------------------------------------

    async def get(self, namespace: str, key: str | int) -> Any | None:
        """Return the cached value, or None if missing or expired."""
        conn = await self._connect()
        now = _now_epoch()

        async with conn.execute(
            "SELECT value, expires_at FROM cache WHERE namespace = ? AND key = ?",
            (namespace, str(key)),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            self.misses += 1
            return None

        value_json, expires_at = row
        if expires_at <= now:
            self.misses += 1
            return None

        self.hits += 1
        return json.loads(value_json)

    async def set(
        self,
        namespace: str,
        key: str | int,
        value: Any,
        ttl: timedelta,
    ) -> None:
        """Store a JSON-serializable value with the given TTL."""
        try:
            value_json = json.dumps(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Cache value for ({namespace!r}, {key!r}) is not JSON-serializable: {exc}"
            ) from exc

        now = _now_epoch()
        expires_at = now + ttl.total_seconds()

        conn = await self._connect()
        await conn.execute(
            """
            INSERT INTO cache (namespace, key, value, cached_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (namespace, key) DO UPDATE SET
                value = excluded.value,
                cached_at = excluded.cached_at,
                expires_at = excluded.expires_at
            """,
            (namespace, str(key), value_json, now, expires_at),
        )
        await conn.commit()

    async def invalidate(self, namespace: str) -> int:
        """Mark every entry in a namespace as expired. Returns rows affected."""
        conn = await self._connect()
        cursor = await conn.execute(
            "UPDATE cache SET expires_at = 0 WHERE namespace = ?",
            (namespace,),
        )
        await conn.commit()
        rowcount = cursor.rowcount
        await cursor.close()
        return rowcount

    async def stats(self) -> dict[str, NamespaceStats]:
        """Return per-namespace counts of total, valid, and expired entries."""
        conn = await self._connect()
        now = _now_epoch()

        async with conn.execute(
            """
            SELECT
                namespace,
                COUNT(*) AS total,
                SUM(CASE WHEN expires_at >  ? THEN 1 ELSE 0 END) AS valid,
                SUM(CASE WHEN expires_at <= ? THEN 1 ELSE 0 END) AS expired
            FROM cache
            GROUP BY namespace
            """,
            (now, now),
        ) as cursor:
            rows = await cursor.fetchall()

        return {
            ns: NamespaceStats(
                total=int(total),
                valid=int(valid or 0),
                expired=int(expired or 0),
            )
            for ns, total, valid, expired in rows
        }


def _now_epoch() -> float:
    """Return the current UTC time as epoch seconds."""
    return datetime.now(timezone.utc).timestamp()
