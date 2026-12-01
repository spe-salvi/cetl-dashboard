"""
Health check endpoints.

``/health`` is deliberately minimal: it returns 200 as long as the
process is up and responsive. It doesn't touch the cache, Canvas, or
any other subsystem, so a healthy response means "the ASGI server is
alive," not "everything downstream works."

``/health/jobs`` tells ``deploy/auto-update.ps1`` whether it is safe to
restart the service: how many jobs are pending or running, and when the
most recent one finished (its results live in memory and are lost on
restart, so the updater gives people time to download them).

Neither route is under ``/api``, so IIS never forwards them (see
``frontend/public/web.config``); they're only reachable on the server.

For deeper checks (Canvas reachability, cache queryable) we'll add a
``/ready`` endpoint later that exercises the actual dependencies.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from elearning_shared.jobs import JobStatus

router = APIRouter(tags=["health"])

_ACTIVE = {JobStatus.PENDING, JobStatus.RUNNING}


@router.get("/health")
async def health() -> dict[str, str]:
    """Return 200 with a small JSON payload."""
    return {"status": "ok"}


@router.get("/health/jobs")
async def health_jobs(request: Request) -> dict[str, Any]:
    """
    Report job activity for the auto-updater.

    ``active`` counts pending and running jobs. ``last_finished_at`` is
    the ISO timestamp of the most recently finished job, or None if no
    job has finished since the service started.
    """
    registry = getattr(request.app.state, "jobs", None)
    jobs = registry.list_jobs() if registry is not None else []
    active = sum(1 for job in jobs if job.status in _ACTIVE)
    finished = [job.finished_at for job in jobs if job.finished_at is not None]
    return {
        "active": active,
        "last_finished_at": max(finished).isoformat() if finished else None,
    }
