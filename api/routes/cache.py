"""
Dashboard-wide cache administration endpoints.

- ``GET  /api/cache/stats`` — hit/miss counters and per-namespace totals
- ``POST /api/cache/invalidate/{namespace}`` — soft-invalidate a namespace.
  Admins only once permissions are enforced (``api.permissions``), since it
  affects every tool for everyone; the stats stay open to all.

The cache is shared across all tools, so these endpoints are shell-level
rather than tool-level. A single "invalidate courses" call clears the
courses namespace for every tool at once.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.dependencies import get_cache
from api.permissions import require_admin_if_enforced
from elearning_shared.cache import SqliteCache

router = APIRouter(prefix="/api/cache", tags=["cache"])


@router.get("/stats")
async def get_stats(cache: SqliteCache = Depends(get_cache)) -> dict:
    """Return hit/miss counters and per-namespace entry counts."""
    return {
        "hits": cache.hits,
        "misses": cache.misses,
        "namespaces": await cache.stats(),
    }


@router.post("/invalidate/{namespace}", dependencies=[Depends(require_admin_if_enforced)])
async def invalidate_namespace(
    namespace: str,
    cache: SqliteCache = Depends(get_cache),
) -> dict:
    """
    Mark every entry in a namespace as expired.

    Returns the number of rows affected. Entries stay on disk until
    overwritten — this is a soft invalidation, not a delete.
    """
    count = await cache.invalidate(namespace)
    return {"namespace": namespace, "invalidated": count}
