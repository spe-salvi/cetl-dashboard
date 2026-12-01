"""
CETL Dashboard shared package.

Public API
----------
- ``ElearningError`` (and subtree) — exception hierarchy for the whole dashboard
- ``Settings``, ``settings``, ``require_env`` — environment-based configuration
- ``setup_logging`` — one-shot logging initialization
- ``RunMetrics`` — timing + counters aggregator with pull-time providers
- ``Job``, ``JobRegistry``, ``JobStatus``, ``Event`` — async job runner with SSE-friendly streaming

Subpackages
-----------
- ``elearning_shared.cache`` — ``Cache`` protocol, ``SqliteCache``, ``RequestCache``, ``CANVAS_TTLS``
- ``elearning_shared.clients`` — ``CanvasClient``, ``retryable``

Other modules (import them directly)
------------------------------------
- ``elearning_shared.paths`` — where the cache, logs, tool data and temp folders live
- ``elearning_shared.web_login`` — automatic Canvas browser-session login (Playwright)
  for tools that scrape or call non-API Canvas pages

Import example::

    from elearning_shared import ElearningError, Settings, setup_logging
    from elearning_shared import RunMetrics, JobRegistry, JobStatus
    from elearning_shared.cache import SqliteCache, CANVAS_TTLS
    from elearning_shared.clients import CanvasClient
"""

from elearning_shared.config import Settings, require_env, settings
from elearning_shared.exceptions import (
    CanvasApiError,
    ConfigError,
    ElearningError,
    LtiError,
    LtiIdNotFoundError,
    LtiSessionError,
    RateLimitError,
)
from elearning_shared.jobs import Event, Job, JobRegistry, JobStatus
from elearning_shared.logging_setup import setup_logging
from elearning_shared.metrics import RunMetrics

__all__ = [
    "CanvasApiError",
    "ConfigError",
    "ElearningError",
    "Event",
    "Job",
    "JobRegistry",
    "JobStatus",
    "LtiError",
    "LtiIdNotFoundError",
    "LtiSessionError",
    "RateLimitError",
    "RunMetrics",
    "Settings",
    "require_env",
    "settings",
    "setup_logging",
]
