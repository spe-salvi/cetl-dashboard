"""
Top-level orchestration for gradebook_export's export run.

Bridges the sync, ``requests`` + ``ThreadPoolExecutor`` pipeline
(``service.py``, ``canvas_client.py``) into this monorepo's Job/SSE
pattern, exactly matching ``teacher_activity_report/orchestration.py``'s
shape: the pipeline runs off the event loop via ``asyncio.to_thread``,
and a thread-safe progress callback is bridged back onto the loop with
``call_soon_threadsafe`` so per-course progress still reaches the SSE
stream even though the pipeline itself runs on a worker thread.

Temp-directory / cleanup design
--------------------------------
Unlike ``download_course_content`` (which downloads a raw per-course
file to disk before archiving), this pipeline holds each course's CSV
bytes in memory (small text files, not the multi-megabyte binary
exports of that tool) and only ever writes one file to disk: the final
archive. So there's no ``raw/`` subdirectory to manage — just
``tempfile.mkdtemp()``'s directory holding the archive, following
``download_course_content/orchestration.py``'s precedent for archive
lifetime: kept until ``GET /{job_id}/download`` has streamed it (the
route deletes the job directory afterward) or the job is
cancelled/deleted (``DELETE /{job_id}`` force-cleans it). A job whose
archive is never downloaded and never cancelled keeps its temp
directory until the process restarts — the same accepted limitation
``download_course_content`` documents.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import shutil
import tempfile
from pathlib import Path

from elearning_shared import paths
from elearning_shared.jobs import Job

from tools.gradebook_export.canvas_client import CanvasClient
from tools.gradebook_export.config import settings as tool_settings
from tools.gradebook_export.exceptions import GradebookCanvasError
from tools.gradebook_export.models import Course, GradebookExport
from elearning_shared import web_login
from tools.gradebook_export.service import (
    CourseService,
    GradebookJobService,
    GradebookService,
    write_archive,
)

logger = logging.getLogger(__name__)


def _course_row(r: dict) -> dict:
    """Flatten one per-course result (which holds a Course object) into the plain JSON row the results table shows."""
    course: Course = r["course"]
    return {
        "course_id": course.id,
        "course_code": course.course_code,
        "course_name": course.name,
        "succeeded": r["succeeded"],
        "error": r["error"],
    }


_AUTH_STATUSES = {401, 403, 422}


def _canary_check(job_svc: GradebookJobService, courses: list[Course]) -> None:
    """
    Try the real "start export" request on the first few courses before
    launching hundreds of workers. If every attempt is refused for an
    auth-type reason (MFA, expired session, bad CSRF), the problem is the
    session -- not any one course -- so stop now with Canvas's reason
    instead of reporting the same failure for every course.
    """
    probe = courses[:3]
    errors: list[str] = []
    for course in probe:
        try:
            job_svc.trigger(course)
            return                      # the session works; carry on
        except GradebookCanvasError as exc:
            if exc.status_code not in _AUTH_STATUSES:
                return                  # a course-level problem; let the run report it
            errors.append(f"{course.course_code}: {exc}")
        except Exception:
            return                      # unexpected: don't block the run on the canary
    raise RuntimeError(
        f"Canvas refused the gradebook export request on all {len(probe)} test "
        f"course(s), so the run was stopped instead of failing all {len(courses)} "
        f"courses. {errors[0]}"
    )


def _run_pipeline(
    client: CanvasClient,
    account_id: int,
    term_id: int | None,
    stop_on_error: bool,
    max_workers: int,
    poll_initial_wait: int,
    poll_interval: int,
    poll_max_wait: int,
    on_progress,
) -> tuple[list[Course], list[GradebookExport], list[dict]]:
    """
    The blocking pipeline body: list courses, export each one's
    gradebook CSV concurrently. Runs entirely off the event loop via
    ``asyncio.to_thread`` (see ``run_gradebook_export``).
    """
    course_svc = CourseService(client, account_id=account_id)
    courses = course_svc.list_courses(enrollment_term_id=term_id)

    if not courses:
        return courses, [], []

    job_svc = GradebookJobService(
        client,
        poll_initial_wait=poll_initial_wait,
        poll_interval=poll_interval,
        poll_max_wait=poll_max_wait,
    )
    gradebook_svc = GradebookService(job_svc, stop_on_error=stop_on_error, max_workers=max_workers)

    _canary_check(job_svc, courses)

    results: list[dict] = []
    exports = list(gradebook_svc.export_courses(courses, on_progress=on_progress, results=results))
    return courses, exports, results


async def _resolve_client(job: Job, *, base_url: str, api_token: str) -> CanvasClient:
    """
    Log in to Canvas automatically (Playwright, backdoor login, MFA solved
    from ``CANVAS_ADMIN_TOTP_SECRET``) and build a ``CanvasClient`` on that
    web session, checked against Canvas before the run starts so a bad
    login fails once rather than once per course.
    """
    if not web_login.auto_login_available():
        raise ValueError(
            "The gradebook export needs to log in to Canvas itself — configure "
            "CANVAS_BACKDOOR_URL/CANVAS_ADMIN_USERNAME/CANVAS_ADMIN_PASSWORD "
            "(+ CANVAS_ADMIN_TOTP_SECRET) in .env."
        )

    job.emit("progress", message="Logging in to Canvas (automatic, with MFA)...")
    try:
        session_cookie, csrf_token, user_agent = await asyncio.to_thread(
            web_login.acquire_web_session, base_url,
        )
        client = CanvasClient(
            base_url=base_url, api_token=api_token,
            session_cookie=session_cookie, csrf_token=csrf_token, user_agent=user_agent,
        )
        await asyncio.to_thread(client.verify_web_session)
    except Exception as exc:
        logger.warning("gradebook_export: automatic login failed: %s", exc)
        raise ValueError(f"Automatic Canvas login failed: {exc}") from exc

    logger.info("gradebook_export: using automatic login")
    return client


async def run_gradebook_export(
    job: Job,
    request_data: dict,
    *,
    account_id: int,
    base_url: str,
    api_token: str,
    archive_password: str,
) -> dict:
    """
    Execute one gradebook_export run: resolve session credentials, list
    the term's courses, export every course's gradebook CSV (sync
    pipeline, off-loop), and pack the successes into one AES-256
    encrypted archive, encrypted with *archive_password* (entered in the
    form for each run; never logged or returned).

    Returns
    -------
    dict
        ``{"term_id", "total_courses", "succeeded", "failed", "courses",
        "archive_path", "job_dir"}``. ``job_dir`` is internal-only —
        stripped before the job snapshot is shown to clients (see
        routes.py) and used by the download/cancel routes to clean up.
    """
    term_id = request_data.get("term_id")
    if term_id is None:
        term_id = tool_settings.default_term_id

    stop_on_error = request_data.get("stop_on_error")
    if stop_on_error is None:
        stop_on_error = tool_settings.default_stop_on_error

    client = await _resolve_client(job, base_url=base_url, api_token=api_token)

    job.emit("start", message=f"Fetching courses for term {term_id or 'all terms'}...")

    loop = asyncio.get_running_loop()

    def on_progress(message: str) -> None:
        """Forward one per-course progress line from the worker thread to the job's SSE stream."""
        # Called from a worker thread (ThreadPoolExecutor, inside
        # asyncio.to_thread) — bounce back onto the event loop rather
        # than calling job.emit() (backed by an asyncio.Queue, not
        # thread-safe) directly. Matches teacher_activity_report's
        # progress-callback bridging exactly.
        loop.call_soon_threadsafe(functools.partial(job.emit, "progress", message=message))

    courses, exports, results = await asyncio.to_thread(
        _run_pipeline,
        client,
        account_id,
        term_id,
        stop_on_error,
        tool_settings.max_concurrent_exports,
        tool_settings.poll_initial_wait,
        tool_settings.poll_interval,
        tool_settings.poll_max_wait,
        on_progress,
    )

    total = len(courses)
    if total == 0:
        job.emit("warning", message="No courses found — nothing to export.")
        return {
            "term_id": term_id,
            "total_courses": 0,
            "succeeded": 0,
            "failed": 0,
            "courses": [],
            "archive_path": None,
            "job_dir": None,
        }

    succeeded = len(exports)
    failed = total - succeeded
    logger.info(
        "gradebook_export: %d succeeded, %d failed (term %s)", succeeded, failed, term_id,
    )

    job_dir = Path(tempfile.mkdtemp(prefix="ge_", dir=paths.temp_dir()))
    archive_path: str | None = None

    if exports:
        job.emit("progress", message=f"Packing {len(exports)} gradebook(s) into an encrypted archive...")
        output_path = job_dir / tool_settings.output_zip_filename
        try:
            written = write_archive(exports, output_path, archive_password)
        except Exception:
            # The job fails without a result, so no route could ever clean this dir up.
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        archive_path = str(written)
    else:
        job.emit("warning", message="No courses succeeded — no archive was written.")
        shutil.rmtree(job_dir, ignore_errors=True)
        job_dir = None

    if failed > 0:
        job.emit("warning", message=f"{failed} course(s) failed to export — see the results for detail.")

    return {
        "term_id": term_id,
        "total_courses": total,
        "succeeded": succeeded,
        "failed": failed,
        "courses": [_course_row(r) for r in results],
        "archive_path": archive_path,
        "job_dir": str(job_dir) if job_dir else None,
    }
