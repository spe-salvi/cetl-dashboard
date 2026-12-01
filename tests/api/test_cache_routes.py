"""Tests for the /api/cache/* endpoints."""

from __future__ import annotations

from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from api.dependencies import get_cache
from api.main import app
from elearning_shared.cache import SqliteCache


@pytest_asyncio.fixture
async def populated_cache(tmp_path):
    """A SqliteCache with a few entries across two namespaces."""
    cache = SqliteCache(tmp_path / "test_cache.db")
    await cache.set("courses", 1, {"name": "A"}, timedelta(hours=1))
    await cache.set("courses", 2, {"name": "B"}, timedelta(hours=1))
    await cache.set("users", 100, {"name": "Alice"}, timedelta(hours=1))
    # Prime the counters with a hit and a miss.
    await cache.get("courses", 1)
    await cache.get("courses", 999)
    yield cache
    await cache.close()


class TestCacheStats:
    def test_stats_returns_hits_and_misses(self, populated_cache):
        """Stats report the persistent cache's hit and miss counters."""
        app.dependency_overrides[get_cache] = lambda: populated_cache
        client = TestClient(app)
        response = client.get("/api/cache/stats")

        assert response.status_code == 200
        payload = response.json()
        assert payload["hits"] == 1
        assert payload["misses"] == 1

    def test_stats_returns_per_namespace(self, populated_cache):
        """Stats break entries down per namespace into total/valid/expired."""
        app.dependency_overrides[get_cache] = lambda: populated_cache
        client = TestClient(app)
        response = client.get("/api/cache/stats")

        namespaces = response.json()["namespaces"]
        assert namespaces["courses"] == {"total": 2, "valid": 2, "expired": 0}
        assert namespaces["users"] == {"total": 1, "valid": 1, "expired": 0}


    async def test_stats_on_empty_cache(self, tmp_path):
        """A brand-new cache reports zero hits/misses and no namespaces."""
        cache = SqliteCache(tmp_path / "empty.db")
        try:
            app.dependency_overrides[get_cache] = lambda: cache
            response = TestClient(app).get("/api/cache/stats")
            assert response.status_code == 200
            assert response.json() == {"hits": 0, "misses": 0, "namespaces": {}}
        finally:
            await cache.close()


class TestCacheInvalidate:
    def test_invalidate_returns_count(self, populated_cache):
        """Invalidating a namespace reports how many entries it expired."""
        app.dependency_overrides[get_cache] = lambda: populated_cache
        client = TestClient(app)
        response = client.post("/api/cache/invalidate/courses")

        assert response.status_code == 200
        payload = response.json()
        assert payload == {"namespace": "courses", "invalidated": 2}

    def test_invalidate_marks_entries_expired(self, populated_cache):
        """After invalidation the namespace's entries show as expired and other namespaces are untouched."""
        app.dependency_overrides[get_cache] = lambda: populated_cache
        client = TestClient(app)
        client.post("/api/cache/invalidate/courses")

        # Stats now reflects the expiry.
        response = client.get("/api/cache/stats")
        namespaces = response.json()["namespaces"]
        assert namespaces["courses"] == {"total": 2, "valid": 0, "expired": 2}
        # Other namespaces untouched.
        assert namespaces["users"] == {"total": 1, "valid": 1, "expired": 0}

    def test_invalidate_empty_namespace_returns_zero(self, populated_cache):
        """Invalidating a namespace with no entries succeeds and reports zero."""
        app.dependency_overrides[get_cache] = lambda: populated_cache
        client = TestClient(app)
        response = client.post("/api/cache/invalidate/never_used")

        assert response.status_code == 200
        assert response.json() == {"namespace": "never_used", "invalidated": 0}
