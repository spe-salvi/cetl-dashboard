"""
Business-logic layer for gradebook_export. Ported from the reference's
``app/services.py`` with no changes to the pipeline shape:

  CourseService         — fetch & filter courses from Canvas
  GradebookJobService   — trigger POST /courses/:id/gradebook_csv,
                          poll /api/v1/progress/:id to completion,
                          and download the resulting CSV
  GradebookService      — orchestrate the per-course export pipeline
                          (ThreadPoolExecutor, same as the reference —
                          this tool is built on requests, not
                          httpx/aiohttp)
  write_archive          — pack CSVs into an AES-256 encrypted zip

Two differences from the reference:

  1. An optional ``on_progress`` callback is threaded through
     ``GradebookService.export_courses`` (called from worker threads)
     so the FastAPI job wrapping this (bridged via ``asyncio.to_thread``
     in ``orchestration.py``) can surface per-course progress over SSE,
     matching ``teacher_activity_report``'s ``progress`` callback shape.
  2. ``write_archive`` is a plain function taking an explicit
     ``output_path`` (this run's job-scoped temp directory — see
     ``orchestration.py``) rather than a class reading a module-level
     ``OUTPUT_PATH`` from settings, matching
     ``download_course_content/service.py``'s ``write_archive``
     convention.

Preserved historical fix: ``poll_until_done`` formats
``Progress.workflow_state`` via ``.value`` wherever it's interpolated
into a message (see the docstring on ``models.Progress`` /
``models.ProgressState``) — a `class Foo(str, Enum)` doesn't format as
its plain string value in an f-string the way you'd expect, and the
reference's own test suite (``test_poll_until_done_raises_on_failed``,
ported below as
``tests/unit/test_service.py::test_poll_until_done_raises_on_failed``)
asserts the message says ``'failed'``, not ``"ProgressState.FAILED"``.
"""

from __future__ import annotations

import logging
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

from tools.gradebook_export.canvas_client import CanvasClient
from tools.gradebook_export.models import (
    Course,
    GradebookExport,
    GradebookJobResponse,
    Progress,
    WorkflowState,
)

logger = logging.getLogger(__name__)

try:
    import pyzipper  # type: ignore
    _HAS_PYZIPPER = True
except ImportError:
    _HAS_PYZIPPER = False
    logger.warning(
        "pyzipper not installed — archive will be unencrypted. "
        "Run `pip install pyzipper` for AES-256 encryption."
    )

ProgressFn = Callable[[str], None]


def _noop(_message: str) -> None:
    """Default progress callback that ignores messages, for callers that don't need per-course progress."""
    pass


# ---------------------------------------------------------------------------
# CourseService
# ---------------------------------------------------------------------------


class CourseService:
    """Retrieves and filters Canvas courses for a given account. GET /api/v1/accounts/:account_id/courses"""

    def __init__(self, client: CanvasClient, account_id: int) -> None:
        """Store the Canvas client and the account ID courses will be listed from."""
        self._client = client
        self._account_id = account_id

    def list_courses(
        self,
        state: list[WorkflowState] | None = None,
        enrollment_term_id: int | None = None,
        exclude_deleted: bool = True,
    ) -> list[Course]:
        """Return all courses for the configured account, optionally restricted to one enrollment term."""
        if state is None:
            state = [WorkflowState.AVAILABLE]

        params: dict = {"with_enrollments": True}
        if enrollment_term_id:
            params["enrollment_term_id"] = enrollment_term_id
        if state:
            params["state[]"] = [s.value for s in state]

        courses = [
            Course.from_api(raw)
            for raw in self._client.paginate(
                f"accounts/{self._account_id}/courses", **params
            )
        ]

        if exclude_deleted:
            courses = [c for c in courses if c.workflow_state != WorkflowState.DELETED]

        logger.info("Found %d courses for account %d.", len(courses), self._account_id)
        return courses


# ---------------------------------------------------------------------------
# GradebookJobService
# ---------------------------------------------------------------------------


class GradebookJobService:
    """
    Drives the three-step gradebook CSV export for a single course:

      1. Trigger  — POST /courses/:id/gradebook_csv          (web controller)
      2. Poll     — GET  /api/v1/progress/:progress_id       (API)
      3. Download — GET  files/:attachment_id/download       (web session)
    """

    def __init__(
        self,
        client: CanvasClient,
        poll_initial_wait: int = 3,
        poll_interval: int = 4,
        poll_max_wait: int = 300,
    ) -> None:
        """Store the Canvas client and poll-timing parameters."""
        self._client = client
        self._poll_initial_wait = poll_initial_wait
        self._poll_interval = poll_interval
        self._poll_max_wait = poll_max_wait

    def trigger(self, course: Course) -> GradebookJobResponse:
        """POST /courses/:id/gradebook_csv -> the job envelope."""
        logger.debug(
            "Triggering gradebook export for course %d (%s).", course.id, course.name
        )
        raw = self._client.post_web(f"courses/{course.id}/gradebook_csv")
        job = GradebookJobResponse.from_api(raw)
        logger.info(
            "Gradebook job started for course %d — progress_id=%d, attachment_id=%d, filename=%s",
            course.id, job.progress_id, job.attachment_id, job.filename,
        )
        return job

    def poll_until_done(self, job: GradebookJobResponse) -> Progress:
        """
        Poll GET /api/v1/progress/:id until the job reaches a terminal state.

        Raises
        ------
        TimeoutError
            Job did not finish within ``poll_max_wait`` seconds.
        RuntimeError
            Job finished with state 'failed'.
        """
        time.sleep(self._poll_initial_wait)
        elapsed = self._poll_initial_wait

        progress = self._fetch_progress(job.progress_id)

        while not progress.is_terminal:
            if elapsed >= self._poll_max_wait:
                raise TimeoutError(
                    f"Progress {job.progress_id} did not complete "
                    f"within {self._poll_max_wait}s."
                )
            logger.debug(
                "Progress %d — state=%s, completion=%.0f%%, elapsed=%ds",
                job.progress_id, progress.workflow_state.value,
                progress.completion, elapsed,
            )
            time.sleep(self._poll_interval)
            elapsed += self._poll_interval
            progress = self._fetch_progress(job.progress_id)

        if not progress.succeeded:
            # .value here is the preserved historical fix — see module docstring.
            raise RuntimeError(
                f"Progress {job.progress_id} ended with state "
                f"'{progress.workflow_state.value}': {progress.message}"
            )

        logger.info("Progress %d complete (%.0f%%).", job.progress_id, progress.completion)
        return progress

    def download_csv(self, job: GradebookJobResponse) -> bytes:
        """Download the completed gradebook CSV's raw bytes via the web session (must be called after poll_until_done succeeds)."""
        logger.debug("Downloading CSV via web session (attachment %d)…", job.attachment_id)
        return self._client.download_web(
            f"files/{job.attachment_id}/download?download_frd=1"
        )

    def _fetch_progress(self, progress_id: int) -> Progress:
        """Fetch and parse the current Progress for a given progress_id."""
        raw = self._client.get(f"progress/{progress_id}")
        return Progress.from_api(raw)


# ---------------------------------------------------------------------------
# GradebookService
# ---------------------------------------------------------------------------


class GradebookService:
    """Orchestrates the full export pipeline across a collection of courses, concurrently (thread pool)."""

    def __init__(
        self,
        job_service: GradebookJobService,
        stop_on_error: bool = False,
        max_workers: int = 20,
    ) -> None:
        """Store the job service, error-handling mode, and thread-pool worker count."""
        self._jobs = job_service
        self._stop_on_error = stop_on_error
        self._max_workers = max_workers

    def export_courses(
        self,
        courses: Iterable[Course],
        on_progress: ProgressFn = _noop,
        results: Optional[list[dict]] = None,
    ) -> Iterator[GradebookExport]:
        """
        Export all courses concurrently, yielding results as they
        complete. ``on_progress`` (called from worker threads) reports
        one line of text per course as it finishes, succeeded or failed
        — the caller is responsible for making it thread-safe if it
        crosses back onto an event loop (see orchestration.py).

        If ``results`` (a plain list) is passed, one dict is appended to
        it per course — ``{"course": Course, "succeeded": bool, "error":
        str | None}`` — regardless of success/failure, so a caller that
        needs a full per-course status table (not just the successful
        exports this generator yields) can build one. Optional and
        purely additive: existing callers that don't pass it see no
        change in behavior.
        """
        course_list = list(courses)
        total = len(course_list)
        succeeded = failed = 0

        logger.info(
            "Starting concurrent export of %d courses (%d workers).",
            total, self._max_workers,
        )

        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            futures = {
                pool.submit(self._export_one, course): course
                for course in course_list
            }
            for future in as_completed(futures):
                course = futures[future]
                try:
                    export = future.result()
                    succeeded += 1
                    on_progress(f"{course.course_code}: exported ({succeeded + failed}/{total})")
                    logger.debug("Exported: %s", course.name)
                    if results is not None:
                        results.append({"course": course, "succeeded": True, "error": None})
                    yield export
                except Exception as exc:
                    failed += 1
                    on_progress(f"{course.course_code}: failed ({succeeded + failed}/{total}) — {exc}")
                    logger.error("FAILED: %s (course %d) — %s", course.name, course.id, exc)
                    logger.debug("Full traceback:", exc_info=True)
                    if results is not None:
                        results.append({"course": course, "succeeded": False, "error": str(exc)})
                    if self._stop_on_error:
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise

        logger.info(
            "Export complete — %d succeeded, %d failed out of %d total.",
            succeeded, failed, total,
        )

    def _export_one(self, course: Course) -> GradebookExport:
        """Run the full trigger -> poll -> download pipeline for one course."""
        job = self._jobs.trigger(course)
        self._jobs.poll_until_done(job)
        csv_bytes = self._jobs.download_csv(job)
        return GradebookExport(course=course, job=job, csv_bytes=csv_bytes)


# ---------------------------------------------------------------------------
# Archive
# ---------------------------------------------------------------------------


def _arcname(export: GradebookExport) -> str:
    """Build the in-archive path for one course's CSV: gradebooks/<CourseName>_<CourseID>_gradebook.csv."""
    return f"gradebooks/{export.course.safe_name}_{export.course.id}_gradebook.csv"


def write_archive(exports: list[GradebookExport], output_path: Path, password: str) -> Path:
    """
    Pack all exports into a single AES-256-encrypted ZIP archive at
    ``output_path``. Requires ``pyzipper``; falls back to an
    unencrypted standard zip (logging a warning) if it's not installed.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pw = password.encode()

    logger.info("Writing %d gradebook(s) -> %s", len(exports), output_path)

    if _HAS_PYZIPPER:
        with pyzipper.AESZipFile(
            output_path, "w",
            compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(pw)
            for export in exports:
                zf.writestr(_arcname(export), export.csv_bytes)
    else:
        logger.warning("pyzipper unavailable — writing UNENCRYPTED zip. Install pyzipper for production use.")
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for export in exports:
                zf.writestr(_arcname(export), export.csv_bytes)

    size_kb = output_path.stat().st_size // 1024
    logger.info("Archive written: %s (%d KB, %d files).", output_path, size_kb, len(exports))
    return output_path.resolve()
