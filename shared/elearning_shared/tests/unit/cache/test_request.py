"""Unit tests for the in-memory RequestCache."""

from __future__ import annotations

from elearning_shared.cache.request import RequestCache


class TestBasicOperations:
    def test_set_and_get_roundtrip(self):
        """A stored value comes back from get()."""
        c = RequestCache()
        c.set("courses", 1, {"name": "A"})
        assert c.get("courses", 1) == {"name": "A"}

    def test_missing_returns_none(self):
        """Getting a key that was never set returns None."""
        c = RequestCache()
        assert c.get("courses", 999) is None

    def test_int_and_str_keys_interchangeable(self):
        """Integer and string forms of the same key hit the same entry."""
        c = RequestCache()
        c.set("courses", 42, "x")
        assert c.get("courses", "42") == "x"
        assert c.get("courses", 42) == "x"

    def test_upsert_overwrites(self):
        """Setting an existing key replaces its value."""
        c = RequestCache()
        c.set("courses", 1, "first")
        c.set("courses", 1, "second")
        assert c.get("courses", 1) == "second"

    def test_namespaces_are_independent(self):
        """The same key in two namespaces holds two separate values."""
        c = RequestCache()
        c.set("courses", 1, "course")
        c.set("users", 1, "user")
        assert c.get("courses", 1) == "course"
        assert c.get("users", 1) == "user"

    def test_stores_arbitrary_python_objects(self):
        """Any Python object can be stored (no JSON requirement)."""
        # Unlike SqliteCache, no JSON constraint.
        c = RequestCache()
        obj = object()
        c.set("t", "k", obj)
        assert c.get("t", "k") is obj


class TestCounters:
    def test_start_at_zero(self):
        """A new cache starts with zero hits and misses."""
        c = RequestCache()
        assert c.hits == 0
        assert c.misses == 0

    def test_hit_on_present_key(self):
        """Getting a present key counts a hit."""
        c = RequestCache()
        c.set("t", 1, "x")
        c.get("t", 1)
        assert c.hits == 1
        assert c.misses == 0

    def test_miss_on_absent_key(self):
        """Getting an absent key counts a miss."""
        c = RequestCache()
        c.get("t", 1)
        assert c.hits == 0
        assert c.misses == 1


class TestClearAndLen:
    def test_len_reflects_size(self):
        """len() reports how many entries are stored."""
        c = RequestCache()
        assert len(c) == 0
        c.set("t", 1, "x")
        c.set("t", 2, "y")
        assert len(c) == 2

    def test_clear_empties_the_cache(self):
        """clear() removes every entry."""
        c = RequestCache()
        c.set("t", 1, "x")
        c.set("t", 2, "y")
        c.clear()
        assert len(c) == 0
        assert c.get("t", 1) is None
