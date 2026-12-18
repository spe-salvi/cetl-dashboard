"""
FastAPI dependency-injection helpers for shared resources.

Each helper pulls a long-lived resource off ``app.state``, populated by
the lifespan handler in ``api.main``. Tool routes take these via
``Depends()``::

    from fastapi import APIRouter, Depends

    from api.dependencies import get_canvas
    from elearning_shared.clients import CanvasClient

    router = APIRouter()

    @router.get("/courses/{course_id}")
    async def read_course(
        course_id: int,
        canvas: CanvasClient = Depends(get_canvas),
    ):
        return await canvas.get_course(course_id)

The ``CanvasClient`` is initialised lazily on first ``get_canvas()`` call
so the process can start (and ``/health`` can respond) even when the
Canvas env vars aren't set — a missing credential only fails the tool
route that needs it, not the shell.
"""

from __future__ import annotations

from fastapi import Request

from elearning_shared.cache import SqliteCache
from elearning_shared.clients import CanvasClient
from elearning_shared.jobs import JobRegistry


def get_cache(request: Request) -> SqliteCache:
    """Return the process-wide SQLite cache from app state."""
    return request.app.state.cache


def get_activity_log(request: Request):
    """Return the process-wide activity log (``api.activity.ActivityLog``) from app state."""
    return request.app.state.activity


def get_job_registry(request: Request) -> JobRegistry:
    """Return the process-wide job registry from app state."""
    return request.app.state.jobs


def get_canvas(request: Request) -> CanvasClient:
    """
    Return the shared Canvas client, constructing it on first use.

    Lazy because Canvas env vars (``CANVAS_BASE_URL``, ``CANVAS_TOKEN``)
    may not be set at startup — for example on a dev box running only
    non-Canvas tools. A missing var raises ``ConfigError`` from the
    ``Settings`` accessor, which ``api.main`` turns into a 503 naming the
    variable on the route that triggered it, rather than blocking the
    whole app from booting.
    """
    state = request.app.state
    if state.canvas is None:
        # Local import to keep this module cheap to import and to defer
        # any .env-loading side effects to first use.
        from elearning_shared.config import settings

        state.canvas = CanvasClient(
            base_url=settings.canvas_base_url,
            token=settings.canvas_token,
            cache=state.cache,
            http_client=state.http,
        )
    return state.canvas


# Header IIS sets on every request from the signed-in Windows user
# (frontend/public/App_Code/RemoteUserModule.cs, after Windows
# Authentication; it also drops any copy a browser sends). The backend
# listens only on 127.0.0.1, so the header can only arrive through IIS.
REMOTE_USER_HEADER = "X-Remote-User"


def get_current_user(request: Request) -> str | None:
    """
    Return the signed-in user IIS passed along, e.g. ``EXAMPLE\\jdoe``.

    None when there is no header or it is blank: local development
    (no IIS in front) or IIS not forwarding the name.
    """
    value = request.headers.get(REMOTE_USER_HEADER, "").strip()
    return value or None
