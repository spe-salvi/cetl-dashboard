"""
Who sent the request being handled right now.

The API's activity middleware (``api.activity``) sets ``current_request``
at the start of every ``/api`` request; code further down — chiefly
``JobRegistry.submit`` — reads it without the user having to be passed
through every tool's route and orchestration code. That is how a job knows
who started it, and how the request's activity entry learns which job it
started.

A ``ContextVar`` is per asyncio task and copied into tasks created from it,
so concurrent requests never see each other's value. Outside a request
(scripts, unit tests) it is None.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class RequestInfo:
    """The signed-in user of the current request, and the jobs it started."""

    user: str | None
    job_ids: list[str] = field(default_factory=list)


current_request: ContextVar[RequestInfo | None] = ContextVar("current_request", default=None)
