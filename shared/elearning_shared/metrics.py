"""
Timing and counter aggregation for the CETL dashboard.

Create a ``RunMetrics`` at the start of a logical operation, register the
counter-owning objects (caches, Canvas clients), record any tool-specific
counters as you go, and call ``snapshot()`` at the end for logs, an API
response, or metrics forwarding.

Pull, not push
--------------
Registered providers are callables invoked at ``snapshot()`` time, so
late-changing state is captured correctly — no need to remember to
"finalize" a cache's counters or copy them into the metrics object.

Usage
-----
::

    from elearning_shared.metrics import RunMetrics

    metrics = RunMetrics()
    metrics.register_cache(persistent_cache)
    metrics.register_canvas_client(canvas)

    for course_id in course_ids:
        try:
            await do_work(course_id)
            metrics.increment("courses_processed")
        except SomeError:
            metrics.increment("errors")

    logger.info("run complete: %s", metrics.snapshot())

The snapshot is a JSON-serializable dict::

    {
        "started_at": "2026-09-16T13:00:00+00:00",
        "elapsed_seconds": 42.198,
        "counters": {"courses_processed": 128, "errors": 3},
        "providers": {
            "cache":  {"hits": 400, "misses": 128},
            "canvas": {"request_count": 128, "error_count": 0},
        },
    }
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any


class RunMetrics:
    """Aggregate timing and counters for one logical operation."""

    def __init__(self) -> None:
        """Start the clock and begin with no providers or counters."""
        self._monotonic_start = time.monotonic()
        self.started_at = datetime.now(timezone.utc)
        self._providers: dict[str, Callable[[], Any]] = {}
        self._counters: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Providers — pulled at snapshot() time
    # ------------------------------------------------------------------

    def register(self, name: str, provider: Callable[[], Any]) -> None:
        """
        Register a callable that returns provider-specific stats.

        The callable is invoked at ``snapshot()`` time, not at
        registration time — so it always reflects the latest state.
        Later registrations under the same name overwrite earlier ones.
        """
        self._providers[name] = provider

    def register_cache(self, cache: Any, *, name: str = "cache") -> None:
        """Register a cache's ``hits`` and ``misses`` attributes."""
        self.register(
            name,
            lambda: {"hits": cache.hits, "misses": cache.misses},
        )

    def register_canvas_client(
        self, client: Any, *, name: str = "canvas"
    ) -> None:
        """Register a Canvas client's request and error counters."""
        self.register(
            name,
            lambda: {
                "request_count": client.request_count,
                "error_count": client.error_count,
            },
        )

    # ------------------------------------------------------------------
    # Ad-hoc counters
    # ------------------------------------------------------------------

    def record(self, key: str, value: Any) -> None:
        """Set a counter to a specific value. Overwrites any existing entry."""
        self._counters[key] = value

    def increment(self, key: str, by: int = 1) -> None:
        """Add to a counter, creating it at zero if absent."""
        self._counters[key] = self._counters.get(key, 0) + by

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def elapsed_seconds(self) -> float:
        """Wall time since construction, measured with a monotonic clock."""
        return time.monotonic() - self._monotonic_start

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable dict of every metric captured so far."""
        return {
            "started_at": self.started_at.isoformat(),
            "elapsed_seconds": round(self.elapsed_seconds(), 3),
            "counters": dict(self._counters),
            "providers": {
                name: provider() for name, provider in self._providers.items()
            },
        }
