"""Unit tests for cache protocol contracts and TTL defaults."""

from __future__ import annotations

from datetime import timedelta

from elearning_shared.cache.protocol import CANVAS_TTLS


class TestCanvasTtls:
    def test_expected_entities_present(self):
        """Every Canvas entity namespace the tools rely on has a TTL entry."""
        for name in (
            "terms",
            "courses",
            "users",
            "quizzes",
            "assignments",
            "external_tools",
            "sub_accounts",
        ):
            assert name in CANVAS_TTLS, f"{name} missing from CANVAS_TTLS"

    def test_all_values_are_timedeltas(self):
        """Every TTL is a timedelta."""
        for name, ttl in CANVAS_TTLS.items():
            assert isinstance(ttl, timedelta), f"{name} TTL is not a timedelta"

    def test_all_ttls_positive(self):
        """No TTL is zero or negative."""
        for name, ttl in CANVAS_TTLS.items():
            assert ttl.total_seconds() > 0, f"{name} has non-positive TTL"

    def test_ttls_match_conventions(self):
        """The TTL values match the defaults documented in CONVENTIONS.md."""
        # These are the values pinned in CONVENTIONS.md.
        assert CANVAS_TTLS["terms"] == timedelta(days=365)
        assert CANVAS_TTLS["courses"] == timedelta(days=30)
        assert CANVAS_TTLS["users"] == timedelta(days=365)
        assert CANVAS_TTLS["quizzes"] == timedelta(days=1)
        assert CANVAS_TTLS["assignments"] == timedelta(days=1)
        assert CANVAS_TTLS["external_tools"] == timedelta(days=7)
        assert CANVAS_TTLS["sub_accounts"] == timedelta(days=30)

    def test_enrollments_not_included(self):
        """Enrollments have no TTL because they change too often to cache."""
        # Deliberately not cached — enrollments change too often.
        assert "enrollments" not in CANVAS_TTLS
