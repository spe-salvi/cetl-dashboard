"""
Retry decorator with full-jitter exponential backoff.

Wraps an async function so transient failures — network hiccups, 429s,
5xx responses — are retried automatically with backoff that spreads
concurrent callers out instead of hammering the server in sync.

What counts as "retryable"
--------------------------
An exception is retried if either:

- It's an instance of one of the concrete types in ``retry_on``, or
- It has a truthy ``is_transient`` attribute.

The attribute path is what our own ``CanvasApiError`` uses: the client
sets ``is_transient=True`` for 5xx responses and ``RateLimitError``
inherits it. Types in ``retry_on`` cover exceptions we don't own — most
importantly ``httpx.TransportError`` and its subclasses.

Backoff schedule
----------------
Full-jitter exponential backoff (AWS Architecture Blog):

    sleep = uniform(0, min(max_delay, base_delay * 2 ** attempt))

Full jitter (as opposed to "equal" or "decorrelated") gives the widest
spread across concurrent retriers and is the recommended default for
retry storms against a shared upstream. Attempts are 0-indexed, so the
first retry sleeps between 0 and ``base_delay`` seconds.

If the exception has a numeric ``retry_after`` attribute (``RateLimitError``
sets it from Canvas's ``Retry-After`` header), the sleep is at least that
many seconds, still capped at ``max_delay``.

Usage
-----
::

    from elearning_shared.clients.retry import retryable
    import httpx

    @retryable(
        max_attempts=5,
        base_delay=1.0,
        max_delay=30.0,
        retry_on=(httpx.TransportError,),
    )
    async def fetch(self, url: str) -> httpx.Response:
        return await self._http.get(url)

Every retry is logged at WARNING with the attempt number and the sleep
duration. The final failure is re-raised unchanged so callers see the
original exception.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)


T = TypeVar("T")


def _backoff_delay(
    exc: BaseException, attempt: int, base_delay: float, max_delay: float
) -> float:
    """
    Pick how long to sleep before the next attempt.

    Normally a full-jitter random delay. If the exception carries a
    ``retry_after`` (seconds the server asked us to wait, e.g. from a 429's
    ``Retry-After`` header), wait at least that long — still capped at
    ``max_delay`` so a huge header can't stall a job indefinitely.
    """
    delay = random.uniform(0, min(max_delay, base_delay * (2 ** attempt)))
    retry_after = getattr(exc, "retry_after", None)
    if isinstance(retry_after, (int, float)) and retry_after > 0:
        delay = max(delay, min(float(retry_after), max_delay))
    return delay


def retryable(
    *,
    max_attempts: int = 5,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    retry_on: tuple[type[BaseException], ...] = (),
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """
    Decorate an async function to retry transient failures with full-jitter backoff.

    Parameters
    ----------
    max_attempts:
        Total attempts including the first. ``max_attempts=1`` disables retry.
    base_delay:
        Base for exponential growth, in seconds. Attempt N sleeps up to
        ``base_delay * 2**N`` seconds (bounded by ``max_delay``).
    max_delay:
        Ceiling for any single sleep, in seconds.
    retry_on:
        Exception types that should be retried in addition to anything
        with a truthy ``is_transient`` attribute.

    Returns
    -------
    Callable
        A decorator that wraps an async function.
    """
    if max_attempts < 1:
        raise ValueError(f"max_attempts must be >= 1, got {max_attempts}")

    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        """Wrap ``func`` in the retry loop configured by the outer ``retryable`` call."""
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            """Call ``func``, retrying retryable failures with backoff until it succeeds or attempts run out."""
            last_exc: BaseException | None = None
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except BaseException as exc:
                    last_exc = exc

                    is_last_attempt = attempt >= max_attempts - 1
                    is_retryable = (
                        isinstance(exc, retry_on)
                        or getattr(exc, "is_transient", False)
                    )

                    if is_last_attempt or not is_retryable:
                        raise

                    delay = _backoff_delay(exc, attempt, base_delay, max_delay)
                    logger.warning(
                        "Retrying %s after %s "
                        "(attempt %d/%d, sleeping %.2fs)",
                        func.__qualname__,
                        exc.__class__.__name__,
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    await asyncio.sleep(delay)

            # Loop only exits by return or re-raise; this line is unreachable
            # but keeps type-checkers content.
            raise last_exc  # type: ignore[misc]

        return wrapper

    return decorator
