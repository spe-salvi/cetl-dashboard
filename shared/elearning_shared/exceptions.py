"""
Domain exception hierarchy for the CETL dashboard.

All exceptions raised by the shared package and by individual tools inherit
from ``ElearningError``, making it easy for callers to catch all application
errors with a single ``except ElearningError`` clause, or to handle specific
failure modes with more targeted catches.

Hierarchy
---------
ElearningError
├── ConfigError               Missing or invalid configuration
├── CanvasApiError            HTTP failure from the Canvas REST API
│   └── RateLimitError        HTTP 429 — rate limit exceeded (always transient)
└── LtiError                  Base for New Quiz LTI service errors
    ├── LtiSessionError       Token expired or Playwright login failed
    └── LtiIdNotFoundError    Canvas assignment ID not in LTI cache/session

Retrying transient failures
---------------------------
``CanvasApiError`` carries an ``is_transient`` boolean set by the client at
raise time. 5xx errors are raised as ``CanvasApiError(is_transient=True)``;
4xx errors (except 429) as ``CanvasApiError(is_transient=False)``. The
retry decorator inspects this attribute rather than the concrete class, so
"should I retry?" is a data question the client answers, not a type
hierarchy the decorator has to navigate.

Usage examples
--------------
Catch all application errors::

    from elearning_shared.exceptions import ElearningError

    try:
        rows = await svc.run()
    except ElearningError as exc:
        logger.error("Run failed: %s", exc)

Handle rate limits specifically::

    from elearning_shared.exceptions import RateLimitError, CanvasApiError

    try:
        data = await client.get_json(url)
    except RateLimitError:
        # Back off longer than the retry decorator handles.
        ...
    except CanvasApiError as exc:
        logger.error("Canvas API error %s: %s", exc.status_code, exc)

Tool-specific errors
--------------------
Individual tools should subclass ``ElearningError`` (or one of its children)
for tool-local error types, keeping the single-catch pattern intact::

    from elearning_shared.exceptions import ElearningError

    class PortfolioProvisionError(ElearningError):
        \"\"\"Raised when portfolio provisioning fails.\"\"\"
"""

from __future__ import annotations


class ElearningError(Exception):
    """Root of the CETL dashboard exception hierarchy."""


class ConfigError(ElearningError):
    """Missing or invalid configuration — usually an environment variable."""


# ---------------------------------------------------------------------------
# Canvas REST API
# ---------------------------------------------------------------------------

class CanvasApiError(ElearningError):
    """
    HTTP failure returned from the Canvas REST API.

    Attributes
    ----------
    status_code : int | None
        HTTP status code, if the failure originated from an HTTP response.
        ``None`` for transport-level failures that raise as this type.
    is_transient : bool
        True if the retry decorator should retry this error (5xx, 429).
        False for permanent failures (4xx other than 429). The client
        sets this at raise time based on the HTTP status; consumers can
        also raise ``CanvasApiError(is_transient=True)`` manually to
        make an error retryable.
    """

    def __init__(
        self,
        message: str = "",
        *,
        status_code: int | None = None,
        is_transient: bool = False,
    ) -> None:
        """Store the message plus the HTTP status and whether a retry might succeed."""
        super().__init__(message)
        self.status_code = status_code
        self.is_transient = is_transient


class RateLimitError(CanvasApiError):
    """
    HTTP 429 — Canvas rate limit exceeded. Always transient.

    ``retry_after`` is how many seconds Canvas asked us to wait (from its
    ``Retry-After`` header), or None if it didn't say; the retry decorator
    waits at least that long before the next attempt. ``url`` is the
    request that was throttled, for logging. Both are optional, so
    ``RateLimitError("msg")`` still works.
    """

    def __init__(
        self,
        message: str = "",
        *,
        retry_after: float | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message, status_code=429, is_transient=True)
        self.retry_after = retry_after
        self.url = url


# ---------------------------------------------------------------------------
# New Quiz LTI service
# ---------------------------------------------------------------------------

class LtiError(ElearningError):
    """Base class for New Quiz LTI service errors."""


class LtiSessionError(LtiError):
    """LTI session token expired, missing, or could not be acquired."""


class LtiIdNotFoundError(LtiError):
    """Canvas assignment ID not found in the LTI cache or current session."""
