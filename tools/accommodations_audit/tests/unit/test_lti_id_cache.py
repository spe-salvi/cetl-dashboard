"""Unit tests for LtiIdCache — the SqliteCache-backed Canvas↔LTI ID mapping."""

from __future__ import annotations

from datetime import timedelta

import pytest
import pytest_asyncio

from elearning_shared.cache import SqliteCache
from tools.accommodations_audit.lti_id_cache import LtiIdCache


@pytest_asyncio.fixture
async def sqlite_cache(tmp_path):
    """A SqliteCache in a temp file, closed after the test."""
    c = SqliteCache(tmp_path / "test.db")
    yield c
    await c.close()


@pytest.fixture
def cache(sqlite_cache):
    """An LtiIdCache over that temp store."""
    return LtiIdCache(sqlite_cache)


class TestGetSet:
    """Single get/set round trips."""
    async def test_set_then_get_roundtrip(self, cache):
        """A stored mapping reads back unchanged."""
        await cache.set(189437, 10199)
        assert await cache.get(189437) == 10199

    async def test_get_missing_returns_none(self, cache):
        """An unknown Canvas ID returns None."""
        assert await cache.get(999999) is None

    async def test_set_overwrites(self, cache):
        """Setting the same Canvas ID again replaces the old LTI ID."""
        await cache.set(189437, 10199)
        await cache.set(189437, 20000)
        assert await cache.get(189437) == 20000


class TestSetMany:
    """Bulk writes."""
    async def test_stores_all_mappings(self, cache):
        """Every mapping in the dict is stored."""
        await cache.set_many({189437: 10199, 189412: 10197})
        assert await cache.get(189437) == 10199
        assert await cache.get(189412) == 10197

    async def test_empty_dict_is_a_noop(self, cache):
        """An empty dict stores nothing and doesn't fail."""
        await cache.set_many({})
        assert await cache.get(1) is None


class TestMissing:
    """Finding which Canvas IDs still need browser discovery."""
    async def test_all_missing_when_cache_empty(self, cache):
        """With nothing cached, every ID is missing."""
        result = await cache.missing([1, 2, 3])
        assert result == [1, 2, 3]

    async def test_none_missing_when_all_cached(self, cache):
        """With everything cached, nothing is missing."""
        await cache.set_many({1: 100, 2: 200, 3: 300})
        assert await cache.missing([1, 2, 3]) == []

    async def test_partial_overlap(self, cache):
        """Only the uncached IDs are reported."""
        await cache.set(2, 200)
        assert await cache.missing([1, 2, 3]) == [1, 3]

    async def test_preserves_input_order(self, cache):
        """Missing IDs come back in the order they were asked for."""
        await cache.set(2, 200)
        assert await cache.missing([3, 1, 2]) == [3, 1]


class TestPersistence:
    """Mappings live in the shared persistent store."""
    async def test_survives_a_new_cache_instance_same_store(self, sqlite_cache):
        """A second LtiIdCache over the same store sees earlier mappings."""
        cache1 = LtiIdCache(sqlite_cache)
        await cache1.set(189437, 10199)

        cache2 = LtiIdCache(sqlite_cache)  # fresh wrapper, same underlying store
        assert await cache2.get(189437) == 10199

    async def test_namespace_does_not_collide_with_canvas_entities(self, sqlite_cache):
        """The lti_ids namespace must not collide with courses/users/etc keyed by the same int."""
        cache = LtiIdCache(sqlite_cache)
        await cache.set(1, 999)
        await sqlite_cache.set("courses", 1, {"name": "Unrelated course"}, timedelta(days=1))

        assert await cache.get(1) == 999
        assert await sqlite_cache.get("courses", 1) == {"name": "Unrelated course"}
