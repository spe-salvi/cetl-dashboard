"""
CETL Dashboard FastAPI application.

Entry point for ``uvicorn api.main:app``. The app has three
responsibilities in the shell layer:

1. Own the long-lived resources (cache, httpx client, job registry) via
   the ASGI lifespan protocol — created at startup, cleaned up at shutdown.
2. Expose shell-level endpoints (``/health``, ``/api/cache/…``).
3. Mount each tool's router at ``/api/<tool_name>/`` — one line per tool,
   added below as tools migrate in Phase 3.

Configuration
-------------
- ``CETL_DATA_DIR`` — folder for the cache, logs, tool data and temp
  files (see ``elearning_shared.paths``). Unset, they stay in the working
  directory as before; ``CACHE_PATH`` / ``LOG_DIR`` still override.
- ``CANVAS_BASE_URL``, ``CANVAS_TOKEN`` (and LTI vars) — read on first
  Canvas call, not at startup. The process can boot without them; only
  Canvas-touching routes fail if they're missing.

Windows + Playwright
---------------------
If you've hit a bare ``NotImplementedError`` from Playwright on Windows
and came here looking for an event-loop-policy fix: that doesn't work
from this module. By the time uvicorn's CLI imports this file, it has
already created its event loop via ``asyncio_run()`` inside
``Server.serve()`` — setting the policy here is too late, the loop
already exists. See ``tools.accommodations_audit.session``'s module
docstring ("Sync API, run in a worker thread") for the actual fix.

Running
-------
Until ``elearning_shared`` is packaged for install (a Phase 1 loose end),
``shared/`` needs to be on the Python path::

    PYTHONPATH=shared uvicorn api.main:app --reload         # dev
    PYTHONPATH=shared uvicorn api.main:app --host 0.0.0.0   # prod

Pytest already picks up ``shared/`` via ``pythonpath`` in pyproject.toml,
so tests don't need this.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from api.routes.cache import router as cache_router
from api.routes.demo import router as demo_router
from api.routes.health import router as health_router
from api.routes.terms import router as terms_router
from elearning_shared import demo, paths
from elearning_shared.cache import SqliteCache
from elearning_shared.exceptions import ConfigError
from elearning_shared.jobs import JobRegistry
from elearning_shared.logging_setup import setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage process-wide resources over the app's lifetime.

    Startup creates the cache, httpx client, and job registry and stashes
    them on ``app.state``. The Canvas client is initialised lazily by
    ``api.dependencies.get_canvas`` so a missing env var only affects
    Canvas-touching routes, not the shell.

    Shutdown closes the cache and httpx client in reverse order.
    """
    setup_logging(level=logging.INFO, log_dir=paths.log_dir())
    logger.info("CETL Dashboard starting (data folder: %s)", paths.data_root() or "working directory")
    paths.clear_temp_dir()

    cache_path = paths.cache_path()
    if demo.is_demo():
        logger.info("DEMO MODE: every Canvas call is answered by the built-in fake Canvas")
    if demo.is_demo() and demo.DEMO_DATA_DIR.resolve() in cache_path.resolve().parents:
        # The fake Canvas is rebuilt on every start, so last run's cached
        # answers (a course published by the demo, say) would be stale.
        # Only ever the demo's own cache: never a real one.
        try:
            cache_path.unlink(missing_ok=True)
        except OSError as exc:   # e.g. another demo process still has it open (Windows)
            logger.warning("Could not clear the demo cache (%s); it may show stale answers", exc)
    app.state.cache = SqliteCache(cache_path)
    app.state.http = demo.http_client() if demo.is_demo() else httpx.AsyncClient()
    app.state.jobs = JobRegistry()
    app.state.canvas = None  # created lazily by get_canvas

    logger.info("Cache: %s, JobRegistry ready", cache_path)

    try:
        yield
    finally:
        logger.info("CETL Dashboard shutting down")
        await app.state.cache.close()
        await app.state.http.aclose()


app = FastAPI(
    title="CETL Dashboard",
    description="Consolidated Canvas LMS tools for a university's CETL team.",
    lifespan=lifespan,
)


@app.exception_handler(ConfigError)
async def config_error_handler(request: Request, exc: ConfigError) -> JSONResponse:
    """
    Map missing-configuration errors to 503 Service Unavailable.

    ConfigError is raised when a required env var (Canvas token, backdoor
    URL, etc.) is not set. It surfaces via the lazy ``get_canvas``
    dependency — Depends() runs before route logic, so this handler
    replaces the default 500 with a 503 that names the missing variable.
    """
    return JSONResponse(
        status_code=503,
        content={
            "detail": str(exc),
            "error": "ConfigError",
        },
    )


# Uploads in demo mode (a public site) are sample files; nothing needs more than this.
DEMO_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@app.middleware("http")
async def demo_guards(request: Request, call_next):
    """
    In demo mode, refuse to start the tools that need a real browser login
    to Canvas, and turn away oversized uploads (the demo may be public).
    """
    if demo.is_demo() and request.method == "POST":
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > DEMO_MAX_UPLOAD_BYTES:
            return JSONResponse(status_code=413, content={
                "detail": f"The demo accepts uploads up to {DEMO_MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
                "error": "DemoUploadTooLarge"})
        parts = request.url.path.split("/")
        tool = parts[2] if len(parts) > 2 and parts[1] == "api" else ""
        if tool in demo.UNAVAILABLE:
            return JSONResponse(status_code=503, content={
                "detail": f"Not available in the demo. {demo.UNAVAILABLE[tool]}", "error": "DemoUnavailable"})
    return await call_next(request)


# Shell-level routes
app.include_router(health_router)
app.include_router(cache_router)
app.include_router(terms_router)
app.include_router(demo_router)

# Tool routers — one line per tool as they migrate:
from tools.accommodations_audit.routes import router as accommodations_audit_router  # noqa: E402
app.include_router(accommodations_audit_router)

from tools.canvas_tab_auditor.routes import router as canvas_tab_auditor_router  # noqa: E402
app.include_router(canvas_tab_auditor_router)

from tools.respondus_settings.routes import router as respondus_settings_router  # noqa: E402
app.include_router(respondus_settings_router)

from tools.users_without_sis_id.routes import router as users_without_sis_id_router  # noqa: E402
app.include_router(users_without_sis_id_router)

from tools.publish_courses.routes import router as publish_courses_router  # noqa: E402
app.include_router(publish_courses_router)

from tools.canvas_string_search.routes import router as canvas_string_search_router  # noqa: E402
app.include_router(canvas_string_search_router)

from tools.ol_student_activity.routes import router as ol_student_activity_router  # noqa: E402
app.include_router(ol_student_activity_router)

from tools.teacher_activity_report.routes import router as teacher_activity_report_router  # noqa: E402
app.include_router(teacher_activity_report_router)

from tools.tii_clarity_courses.routes import router as tii_clarity_courses_router  # noqa: E402
app.include_router(tii_clarity_courses_router)

from tools.ms_lti_report.routes import router as ms_lti_report_router  # noqa: E402
app.include_router(ms_lti_report_router)

from tools.readygo_feed.routes import router as readygo_feed_router  # noqa: E402
app.include_router(readygo_feed_router)

from tools.delete_inactive.routes import router as delete_inactive_router  # noqa: E402
app.include_router(delete_inactive_router)

from tools.portfolio_provisioning.routes import router as portfolio_provisioning_router  # noqa: E402
app.include_router(portfolio_provisioning_router)

from tools.portfolio_copy.routes import router as portfolio_copy_router  # noqa: E402
app.include_router(portfolio_copy_router)

from tools.download_course_content.routes import router as download_course_content_router  # noqa: E402
app.include_router(download_course_content_router)

from tools.gradebook_export.routes import router as gradebook_export_router  # noqa: E402
app.include_router(gradebook_export_router)

from tools.pdf_to_docx.routes import router as pdf_to_docx_router  # noqa: E402
app.include_router(pdf_to_docx_router)

from tools.lpi_management.routes import router as lpi_management_router  # noqa: E402
app.include_router(lpi_management_router)

from tools.upload_blanks.routes import router as upload_blanks_router  # noqa: E402
app.include_router(upload_blanks_router)

from tools.gk_student_activity.routes import router as gk_student_activity_router  # noqa: E402
app.include_router(gk_student_activity_router)


# Single-service hosting (the Render demo): serve the built frontend too.
# Must come after every API router so /api, /health and /docs win.
from api.frontend import frontend_dist, mount_frontend  # noqa: E402

if (_dist := frontend_dist()) is not None:
    mount_frontend(app, _dist)
