"""Unit tests for the SQLite-backed persistent cache."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio

from elearning_shared.cache.sqlite import SqliteCache


@pytest_asyncio.fixture
async def cache(tmp_path: Path):
    """A fresh SqliteCache with its own file, closed after the test."""
    c = SqliteCache(tmp_path / "cache.db")
    yield c
    await c.close()


class TestBasicOperations:
    async def test_set_and_get_roundtrip(self, cache):
        """A stored value comes back from get()."""
        await cache.set("courses", 12345, {"name": "Course A"}, timedelta(hours=1))
        assert await cache.get("courses", 12345) == {"name": "Course A"}

    async def test_missing_key_returns_none(self, cache):
        """Getting an unknown key returns None."""
        assert await cache.get("courses", 99999) is None

    async def test_missing_namespace_returns_none(self, cache):
        """Getting from an unknown namespace returns None."""
        await cache.set("courses", 1, "x", timedelta(hours=1))
        assert await cache.get("users", 1) is None

    async def test_int_and_str_keys_interchangeable(self, cache):
        """Integer and string forms of the same key hit the same row."""
        await cache.set("courses", 42, "value", timedelta(hours=1))
        assert await cache.get("courses", "42") == "value"
        assert await cache.get("courses", 42) == "value"

    async def test_upsert_overwrites(self, cache):
        """Setting an existing key replaces its value."""
        await cache.set("courses", 1, "first", timedelta(hours=1))
        await cache.set("courses", 1, "second", timedelta(hours=1))
        assert await cache.get("courses", 1) == "second"

    async def test_various_json_types(self, cache):
        """Dicts, lists, strings, numbers and booleans all round-trip through JSON."""
        await cache.set("t", "dict", {"a": 1, "b": [2, 3]}, timedelta(hours=1))
        await cache.set("t", "list", [1, 2, 3], timedelta(hours=1))
        await cache.set("t", "str", "hello", timedelta(hours=1))
        await cache.set("t", "int", 42, timedelta(hours=1))
        await cache.set("t", "float", 3.14, timedelta(hours=1))
        await cache.set("t", "bool", True, timedelta(hours=1))

        assert await cache.get("t", "dict") == {"a": 1, "b": [2, 3]}
        assert await cache.get("t", "list") == [1, 2, 3]
        assert await cache.get("t", "str") == "hello"
        assert await cache.get("t", "int") == 42
        assert await cache.get("t", "float") == 3.14
        assert await cache.get("t", "bool") is True


class TestExpiry:
    async def test_expired_entry_returns_none(self, cache):
        """An entry whose TTL has passed reads as missing."""
        await cache.set("courses", 1, "value", timedelta(seconds=-1))
        assert await cache.get("courses", 1) is None

    async def test_zero_ttl_expires_immediately(self, cache):
        """A zero TTL makes the entry expire immediately."""
        await cache.set("courses", 1, "value", timedelta(0))
        assert await cache.get("courses", 1) is None

    async def test_positive_ttl_is_valid(self, cache):
        """An entry within its TTL is returned."""
        await cache.set("courses", 1, "value", timedelta(hours=1))
        assert await cache.get("courses", 1) == "value"


class TestCounters:
    async def test_start_at_zero(self, cache):
        """A new cache starts with zero hits and misses."""
        assert cache.hits == 0
        assert cache.misses == 0

    async def test_hits_increment_on_valid_get(self, cache):
        """Reading a valid entry counts a hit."""
        await cache.set("courses", 1, "x", timedelta(hours=1))
        await cache.get("courses", 1)
        assert cache.hits == 1
        assert cache.misses == 0

    async def test_misses_increment_on_missing_key(self, cache):
        """Reading a missing key counts a miss."""
        await cache.get("courses", 999)
        assert cache.misses == 1
        assert cache.hits == 0

    async def test_misses_increment_on_expired(self, cache):
        """Reading an expired entry counts a miss, not a hit."""
        await cache.set("courses", 1, "x", timedelta(seconds=-1))
        await cache.get("courses", 1)
        assert cache.misses == 1
        assert cache.hits == 0


class TestInvalidate:
    async def test_invalidate_marks_namespace_expired(self, cache):
        """invalidate() marks every entry in the namespace as expired."""
        await cache.set("courses", 1, "a", timedelta(hours=1))
        await cache.set("courses", 2, "b", timedelta(hours=1))
        count = await cache.invalidate("courses")
        assert count == 2
        assert await cache.get("courses", 1) is None
        assert await cache.get("courses", 2) is None

    async def test_invalidate_leaves_other_namespaces_alone(self, cache):
        """invalidate() leaves other namespaces valid."""
        await cache.set("courses", 1, "a", timedelta(hours=1))
        await cache.set("users", 1, "b", timedelta(hours=1))
        await cache.invalidate("courses")
        assert await cache.get("courses", 1) is None
        assert await cache.get("users", 1) == "b"

    async def test_invalidate_empty_namespace_returns_zero(self, cache):
        """Invalidating an empty namespace reports zero rows."""
        assert await cache.invalidate("never_used") == 0


class TestStats:
    async def test_empty_cache_has_no_stats(self, cache):
        """An empty cache reports no namespaces in stats()."""
        assert await cache.stats() == {}

    async def test_stats_per_namespace(self, cache):
        """stats() counts total/valid/expired per namespace."""
        await cache.set("courses", 1, "a", timedelta(hours=1))
        await cache.set("courses", 2, "b", timedelta(hours=1))
        await cache.set("users", 1, "c", timedelta(hours=1))

        stats = await cache.stats()

        assert stats["courses"] == {"total": 2, "valid": 2, "expired": 0}
        assert stats["users"] == {"total": 1, "valid": 1, "expired": 0}

    async def test_stats_counts_expired_entries(self, cache):
        """stats() counts expired entries separately from valid ones."""
        await cache.set("courses", 1, "a", timedelta(seconds=-1))
        await cache.set("courses", 2, "b", timedelta(hours=1))

        stats = await cache.stats()

        assert stats["courses"] == {"total": 2, "valid": 1, "expired": 1}


class TestSerialization:
    async def test_non_json_serializable_raises(self, cache):
        """Storing a value that can't be JSON-encoded raises ValueError."""
        with pytest.raises(ValueError, match="not JSON-serializable"):
            await cache.set("t", "k", {1, 2, 3}, timedelta(hours=1))  # sets aren't JSON

    async def test_error_message_names_namespace_and_key(self, cache):
        """The serialization error names the namespace and key."""
        with pytest.raises(ValueError) as exc_info:
            await cache.set("courses", 42, object(), timedelta(hours=1))
        message = str(exc_info.value)
        assert "'courses'" in message
        assert "42" in message


class TestPersistence:
    async def test_data_survives_reopening(self, tmp_path):
        """Entries written by one cache instance are readable after reopening the same file."""
        path = tmp_path / "persist.db"

        c1 = SqliteCache(path)
        await c1.set("courses", 1, {"name": "A"}, timedelta(hours=1))
        await c1.close()

        c2 = SqliteCache(path)
        try:
            assert await c2.get("courses", 1) == {"name": "A"}
        finally:
            await c2.close()

    async def test_async_context_manager(self, tmp_path):
        """The cache works as an async context manager and closes on exit."""
        path = tmp_path / "ctx.db"
        async with SqliteCache(path) as c:
            await c.set("courses", 1, "x", timedelta(hours=1))
            assert await c.get("courses", 1) == "x"


class TestConcurrency:
    async def test_concurrent_first_use_opens_once(self, tmp_path):
        """A burst of concurrent first calls opens the database connection only once."""
        # Fire many gets before any set — this races the lazy _connect().
        c = SqliteCache(tmp_path / "concurrent.db")
        try:
            results = await asyncio.gather(*[c.get("t", i) for i in range(10)])
            assert all(r is None for r in results)
            assert c.misses == 10
        finally:
            await c.close()

    async def test_concurrent_sets_all_land(self, cache):
        """Many concurrent set() calls all get written."""
        await asyncio.gather(
            *[
                cache.set("courses", i, f"course-{i}", timedelta(hours=1))
                for i in range(20)
            ]
        )
        for i in range(20):
            assert await cache.get("courses", i) == f"course-{i}"


class TestClose:
    async def test_close_is_idempotent(self, tmp_path):
        """Calling close() twice is safe."""
        c = SqliteCache(tmp_path / "closetest.db")
        await c.set("t", 1, "x", timedelta(hours=1))
        await c.close()
        await c.close()  # must not raise

    async def test_close_before_open_is_safe(self, tmp_path):
        """Closing a cache that was never opened is safe."""
        c = SqliteCache(tmp_path / "unopened.db")
        await c.close()  # never opened; must not raise
