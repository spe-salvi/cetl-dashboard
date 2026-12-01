"""
Top-level orchestration for teacher_activity_report.

The pipeline itself (courses -> teacher pairs -> comment data -> scrape +
merge) is sync, `ThreadPoolExecutor`-based code (see service.py) — per
explicit user approval, kept that way rather than rewritten as asyncio,
since it's the only tool in the suite that scrapes HTML with `requests`+
BeautifulSoup rather than calling a REST endpoint. `run_teacher_activity_
report` bridges it into the Job/SSE pattern with `asyncio.to_thread`, and
threads a thread-safe progress callback back into the event loop with
`call_soon_threadsafe` so phase-level progress still reaches the SSE
stream even though the pipeline itself runs off-loop.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import threading

from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from elearning_shared import web_login
from tools.teacher_activity_report.canvas_client import CanvasClient
from tools.teacher_activity_report.config import settings as tool_settings
from tools.teacher_activity_report.service import run_report

logger = logging.getLogger(__name__)


def _resolve_base_url(env: str) -> str:
    """live -> the shared plain CANVAS_BASE_URL; beta -> CANVAS_BASE_URL_BETA."""
    from elearning_shared.config import settings as shared_settings
    if env == "beta":
        return tool_settings.canvas_base_url_beta
    return shared_settings.canvas_base_url


def _resolve_token(env: str) -> str:
    """Pick the API token matching `_resolve_base_url`: the shared CANVAS_TOKEN for live, CANVAS_TOKEN_BETA for beta."""
    from elearning_shared.config import settings as shared_settings
    if env == "beta":
        return tool_settings.canvas_token_beta
    return shared_settings.canvas_token


async def run_teacher_activity_report(job: Job, request_data: dict, *, account_id: int | None = None) -> dict:
    """
    Execute one report run: check the request, log in to Canvas
    automatically, run the (blocking) fetch/scrape/merge pipeline off the
    event loop, and return ``{"rows": [...], "stats": {...}, "metrics": {...}}``.

    Submitted to the JobRegistry by routes.start_run. Skipped courses/pairs
    become ``warning`` events and are counted in ``stats["warning_count"]``.
    """
    from elearning_shared.config import settings as shared_settings

    metrics = RunMetrics()

    env = request_data.get("env", "live")
    term_id = request_data.get("term_id")
    if not term_id:
        raise ValueError("term_id is required.")

    search_term = request_data.get("search_term") or tool_settings.search_term
    max_workers = request_data.get("max_workers") or tool_settings.max_workers
    comment_workers = request_data.get("comment_workers") or tool_settings.comment_workers
    resolved_account_id = account_id or request_data.get("account_id") or shared_settings.canvas_account_id

    if env != "live":
        raise ValueError(
            "This report logs in to Canvas automatically, which only works on the live "
            "instance — beta isn't supported."
        )
    if not web_login.auto_login_available():
        raise ValueError(
            "This report needs to log in to Canvas itself — configure "
            "CANVAS_BACKDOOR_URL/CANVAS_ADMIN_USERNAME/CANVAS_ADMIN_PASSWORD "
            "(+ CANVAS_ADMIN_TOTP_SECRET) in .env."
        )

    base_url = _resolve_base_url(env)
    token = _resolve_token(env)

    # The teacher-activity page has no API; scraping it needs a real browser
    # session. Log in (MFA included) the same way gradebook_export does, and
    # keep the login browser's User-Agent: Canvas refuses the session under
    # any other one.
    job.emit("start", message="Logging in to Canvas (automatic, with MFA)...")
    try:
        session_cookie, csrf_token, user_agent = await asyncio.to_thread(
            web_login.acquire_web_session, base_url,
        )
    except Exception as exc:
        logger.warning("teacher_activity_report: automatic login failed: %s", exc)
        raise ValueError(f"Automatic Canvas login failed: {exc}") from exc
    cookies = {"canvas_session": session_cookie, "_csrf_token": csrf_token}

    job.emit("progress", message=f"Resolving courses for term {term_id} ({env})...")

    loop = asyncio.get_running_loop()
    warnings: list[str] = []
    stop = threading.Event()

    def progress(message: str) -> None:
        """Forward a phase message from the worker thread to the job's SSE stream."""
        # job.emit() pushes onto an asyncio.Queue, which isn't thread-safe;
        # hop back onto the event loop instead of calling it directly.
        loop.call_soon_threadsafe(functools.partial(job.emit, "progress", message=message))

    def warn(message: str) -> None:
        """Record a skipped course/pair and forward it to the SSE stream as a warning."""
        warnings.append(message)
        loop.call_soon_threadsafe(functools.partial(job.emit, "warning", message=message))

    client = CanvasClient(base_url=base_url, token=token, account_id=resolved_account_id, pool_size=max_workers)

    try:
        rows = await asyncio.to_thread(
            run_report,
            client=client,
            base_url=base_url,
            cookies=cookies,
            user_agent=user_agent,
            term_id=term_id,
            search_term=search_term,
            max_workers=max_workers,
            comment_workers=comment_workers,
            progress=progress,
            warn=warn,
            stop=stop,
        )
    except asyncio.CancelledError:
        # Cancelling the task doesn't stop the worker thread; tell it to quit early.
        stop.set()
        raise

    unique_courses = {r.get("SIS Course ID") for r in rows if r.get("SIS Course ID")}
    unique_teachers = {r.get("Teacher Name") for r in rows if r.get("Teacher Name")}

    stats = {
        "term_id": term_id,
        "env": env,
        "search_term": search_term,
        "row_count": len(rows),
        "course_count": len(unique_courses),
        "teacher_count": len(unique_teachers),
        "warning_count": len(warnings),
    }
    metrics.record("row_count", len(rows))

    logger.info("teacher_activity_report %s complete: term=%s rows=%d", job.id, term_id, len(rows))

    if not rows:
        job.emit("warning", message="No report rows were produced — check the term and search term.")

    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot()}
