"""
Persistent cache mapping Canvas assignment IDs to LTI assignment IDs.

The LTI assignment ID is the internal identifier used by the New Quiz LTI
service (example.quiz-lti-pdx-prod.instructure.com). It differs from the
Canvas assignment ID and cannot be derived from Canvas API responses alone —
it must be discovered by intercepting the LTI launch handshake (see
``session.acquire_lti_session``).

This mapping never changes for a given assignment once discovered, so it's
stored in the shared ``SqliteCache`` under the ``accommodations_audit:lti_ids``
namespace with an effectively-permanent TTL — Playwright only needs to run
for quizzes not yet seen in any previous audit run, across any process
restart, since the mapping lives in the same persistent store as every
other cached Canvas entity.

This previously lived in a standalone local JSON file
(``.lti_id_cache.json``), predating the shared cache package. Moved here
once the LTI wiring was actually connected to a live run — there was no
reason for it to be the one cache in the system still using its own
storage mechanism.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from elearning_shared.cache import Cache

logger = logging.getLogger(__name__)

_NAMESPACE = "accommodations_audit:lti_ids"

# This mapping is immutable once discovered — a 10-year TTL is "permanent"
# for practical purposes without requiring the cache to support a literal
# no-expiry sentinel.
_TTL = timedelta(days=3650)


class LtiIdCache:
    """
    Read/write cache for Canvas assignment ID → LTI assignment ID mappings.

    Thin wrapper around a shared ``Cache`` instance — all methods are
    async, matching the underlying store.
    """

    def __init__(self, cache: Cache) -> None:
        """Wrap the shared persistent cache (the same SqliteCache the rest of the dashboard uses)."""
        self._cache = cache

    async def get(self, canvas_assignment_id: int) -> int | None:
        """Return the LTI assignment ID for a Canvas assignment, or None."""
        return await self._cache.get(_NAMESPACE, canvas_assignment_id)

    async def set(self, canvas_assignment_id: int, lti_assignment_id: int) -> None:
        """Store a single mapping."""
        await self._cache.set(_NAMESPACE, canvas_assignment_id, lti_assignment_id, _TTL)
        logger.debug(
            "LTI ID cache: %d → %d (persisted)",
            canvas_assignment_id, lti_assignment_id,
        )

    async def set_many(self, mappings: dict[int, int]) -> None:
        """Store multiple mappings."""
        for canvas_id, lti_id in mappings.items():
            await self._cache.set(_NAMESPACE, canvas_id, lti_id, _TTL)
        logger.debug("LTI ID cache: stored %d mappings (persisted)", len(mappings))

    async def missing(self, canvas_assignment_ids: list[int]) -> list[int]:
        """Return the subset of IDs not yet in the cache."""
        missing_ids = []
        for cid in canvas_assignment_ids:
            if await self.get(cid) is None:
                missing_ids.append(cid)
        return missing_ids
