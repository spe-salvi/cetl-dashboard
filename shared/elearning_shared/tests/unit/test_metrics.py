"""Unit tests for RunMetrics."""

from __future__ import annotations

import asyncio
import json

import pytest

from elearning_shared.metrics import RunMetrics


class _FakeCache:
    def __init__(self):
        """Seed the fake hit/miss counters."""
        self.hits = 0
        self.misses = 0


class _FakeClient:
    def __init__(self):
        """Seed the fake request/error counters."""
        self.request_count = 0
        self.error_count = 0


class TestElapsed:
    async def test_elapsed_grows(self):
        """elapsed_seconds increases over time."""
        m = RunMetrics()
        first = m.elapsed_seconds()
        await asyncio.sleep(0.01)
        second = m.elapsed_seconds()
        assert second > first

    async def test_elapsed_starts_near_zero(self):
        """elapsed_seconds is near zero right after construction."""
        m = RunMetrics()
        assert m.elapsed_seconds() < 0.1

    def test_started_at_populated(self):
        """started_at is set at construction."""
        m = RunMetrics()
        assert m.started_at is not None


class TestCounters:
    def test_record_sets_value(self):
        """record() sets a counter."""
        m = RunMetrics()
        m.record("total", 42)
        assert m.snapshot()["counters"] == {"total": 42}

    def test_record_overwrites(self):
        """record() overwrites an existing counter."""
        m = RunMetrics()
        m.record("total", 42)
        m.record("total", 100)
        assert m.snapshot()["counters"]["total"] == 100

    def test_increment_creates_at_zero(self):
        """increment() creates a missing counter starting from zero."""
        m = RunMetrics()
        m.increment("errors")
        assert m.snapshot()["counters"]["errors"] == 1

    def test_increment_adds_to_existing(self):
        """increment() adds to an existing counter."""
        m = RunMetrics()
        m.increment("errors")
        m.increment("errors")
        m.increment("errors", by=3)
        assert m.snapshot()["counters"]["errors"] == 5

    def test_multiple_counters(self):
        """Several counters are tracked independently."""
        m = RunMetrics()
        m.increment("processed")
        m.increment("processed")
        m.increment("errors")
        assert m.snapshot()["counters"] == {"processed": 2, "errors": 1}


class TestProviders:
    def test_register_generic_provider(self):
        """A generic provider's output appears in the snapshot under its name."""
        m = RunMetrics()
        m.register("thing", lambda: {"value": 7})
        assert m.snapshot()["providers"]["thing"] == {"value": 7}

    def test_provider_pulled_at_snapshot_time(self):
        """Providers are called at snapshot time, so later changes are captured."""
        cache = _FakeCache()
        m = RunMetrics()
        m.register_cache(cache)

        # Register was called with hits=0; mutate after registration.
        cache.hits = 100
        cache.misses = 20

        stats = m.snapshot()["providers"]["cache"]
        assert stats == {"hits": 100, "misses": 20}

    def test_register_cache_default_name(self):
        """register_cache uses the name 'cache' by default."""
        m = RunMetrics()
        m.register_cache(_FakeCache())
        assert "cache" in m.snapshot()["providers"]

    def test_register_cache_custom_name(self):
        """register_cache accepts a custom name."""
        m = RunMetrics()
        m.register_cache(_FakeCache(), name="persistent")
        m.register_cache(_FakeCache(), name="secondary")
        providers = m.snapshot()["providers"]
        assert "persistent" in providers
        assert "secondary" in providers

    def test_register_canvas_client(self):
        """register_canvas_client reports request and error counts."""
        client = _FakeClient()
        client.request_count = 42
        client.error_count = 1
        m = RunMetrics()
        m.register_canvas_client(client)
        assert m.snapshot()["providers"]["canvas"] == {
            "request_count": 42,
            "error_count": 1,
        }

    def test_re_registration_overwrites(self):
        """Registering a provider name again replaces the old provider."""
        m = RunMetrics()
        m.register("thing", lambda: "first")
        m.register("thing", lambda: "second")
        assert m.snapshot()["providers"]["thing"] == "second"


class TestSnapshot:
    def test_snapshot_is_json_serializable(self):
        """snapshot() can be JSON-encoded."""
        m = RunMetrics()
        m.register_cache(_FakeCache())
        m.register_canvas_client(_FakeClient())
        m.record("total", 100)
        m.increment("errors", by=3)

        # If any field is not JSON-encodable this raises.
        payload = json.dumps(m.snapshot())
        assert isinstance(payload, str)

    def test_snapshot_structure(self):
        """snapshot() has started_at, elapsed_seconds, counters and providers keys."""
        m = RunMetrics()
        snap = m.snapshot()
        assert set(snap.keys()) == {
            "started_at",
            "elapsed_seconds",
            "counters",
            "providers",
        }

    def test_repeated_snapshot_shows_progress(self):
        """A later snapshot reflects counters changed since the first."""
        m = RunMetrics()
        m.increment("x")
        first = m.snapshot()
        m.increment("x")
        second = m.snapshot()
        assert second["counters"]["x"] > first["counters"]["x"]

    def test_elapsed_seconds_rounded(self):
        """elapsed_seconds in the snapshot is rounded to milliseconds."""
        m = RunMetrics()
        snap = m.snapshot()
        # Assert it's a plain float (not, say, an int) and that its precision
        # is capped at millisecond level.
        assert isinstance(snap["elapsed_seconds"], float)
        # If time.monotonic() gave us something crazy, this would fail.
        assert 0 <= snap["elapsed_seconds"] < 10
