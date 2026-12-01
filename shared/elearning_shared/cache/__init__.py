"""
Cache implementations for the CETL dashboard.

Public API
----------
- ``Cache`` — the protocol every persistent cache implementation satisfies
- ``NamespaceStats`` — per-namespace stats returned by ``Cache.stats()``
- ``CANVAS_TTLS`` — TTL defaults for Canvas entity namespaces
- ``SqliteCache`` — persistent async cache, aiosqlite-backed
- ``RequestCache`` — per-request in-memory cache

Import example::

    from elearning_shared.cache import SqliteCache, RequestCache, CANVAS_TTLS
"""

from elearning_shared.cache.protocol import CANVAS_TTLS, Cache, NamespaceStats
from elearning_shared.cache.request import RequestCache
from elearning_shared.cache.sqlite import SqliteCache

__all__ = [
    "CANVAS_TTLS",
    "Cache",
    "NamespaceStats",
    "RequestCache",
    "SqliteCache",
]
