"""
Top-level orchestration for download_course_content's export run.

Adapts the reference's ``app/service.run_export`` + its background-task
``_execute_run`` (in the reference's own ``api/routes.py``) into this
monorepo's Job/SSE pattern (``elearning_shared.jobs.Job``/
``JobRegistry``), mirroring ``delete_inactive``/``portfolio_provisioning``/
``portfolio_copy``.

Temp-directory / cleanup design
--------------------------------
The reference downloads every course's raw ``.imscc`` file into one
process-wide ``canvas_export_tmp/`` directory shared across every run,
and never deletes those files automatically (that's what its
``--clean-tmp`` CLI flag was for). Neither shape fits a long-lived
shared FastAPI process with no CLI:

- Each job gets its own ``tempfile.mkdtemp()`` working directory (under
  ``<CETL_DATA_DIR>/tmp`` when that is set, else the system temp
  folder), so two concurrent runs can never collide.
- Raw ``.imscc`` files are deleted as soon as the archive that packs
  them is written (or immediately, if nothing succeeded and no archive
  was written at all) — the archive supersedes them.
- If the run fails or is cancelled at any point, the whole working
  directory is deleted before the error/cancellation propagates, so a
  failed run never leaves course content on disk.
- The archive itself is kept until either ``GET /{job_id}/download``
  has fully streamed it (the route deletes the whole job directory as a
  background task afterward) or the job is cancelled/deleted via
  ``DELETE /{job_id}`` (see routes.py). A job whose archive is never
  downloaded and never cancelled keeps its temp directory until the
  process restarts (``<CETL_DATA_DIR>/tmp`` is cleared at startup).
- The directory's path is never put in the job result — the result is
  sent to browsers. It is recorded server-side in ``workspaces.py``.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

from elearning_shared import paths
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import Job

from tools.download_course_content import canvas_ops, service, workspaces
from tools.download_course_content.config import settings as tool_settings
from tools.download_course_content.models import Course, ExportResult

logger = logging.getLogger(__name__)


def _course_row(r: ExportResult) -> dict:
    """Turn one course's export outcome into the plain dict served by ``GET /{job_id}/courses``."""
    return {
        "course_id": r.course.id,
        "course_code": r.course.course_code,
        "course_name": r.course.name,
        "succeeded": r.succeeded,
        "error": r.error,
    }


async def run_download_course_content(
    job: Job,
    term_id: int | None,
    *,
    canvas: CanvasClient,
    account_id: int,
) -> dict:
    """
    Run one export job end to end: list the term's courses, export and
    download each one under two concurrency limits (exports in flight,
    file downloads), then pack the successful files into one encrypted zip.

    Returns ``{"term_id", "total_courses", "succeeded", "failed",
    "courses", "has_archive", "archive_filename"}``. ``has_archive`` is
    False when no course succeeded (no archive is written then). The
    archive's location on disk is kept in ``workspaces``, not here.
    """
    effective_term = term_id if term_id is not None else tool_settings.default_term_id
    if effective_term is None:
        raise ValueError(
            "No term_id was given and CANVAS_TERM_ID is not set — "
            "provide a term_id in the request body."
        )
    # Read the archive password before doing any work: a missing
    # ZIP_PASSWORD would otherwise only surface after every course in
    # the term had been exported and downloaded, throwing all of it away.
    password = tool_settings.zip_password

    job_dir = Path(tempfile.mkdtemp(prefix="dcc_", dir=paths.temp_dir()))
    try:
        result = await _export_term(job, canvas, account_id, effective_term, job_dir, password)
    except BaseException:
        # Failure or cancellation (CancelledError) — never leave
        # half-downloaded course content behind.
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    if result["has_archive"]:
        workspaces.register(job.id, job_dir)
    else:
        shutil.rmtree(job_dir, ignore_errors=True)
    return result


async def _export_term(
    job: Job,
    canvas: CanvasClient,
    account_id: int,
    term_id: int,
    job_dir: Path,
    password: str,
) -> dict:
    """
    The body of a run, working inside ``job_dir``. Called by
    ``run_download_course_content``, which owns creating and cleaning up
    the directory.
    """
    raw_dir = job_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    job.emit("start", message=f"Fetching courses for term {term_id}...")
    courses = await canvas_ops.get_courses(canvas, account_id, term_id)

    if not courses:
        job.emit("warning", message="No courses found for this term — nothing to export.")
        return {
            "term_id": term_id,
            "total_courses": 0,
            "succeeded": 0,
            "failed": 0,
            "courses": [],
            "has_archive": False,
            "archive_filename": None,
        }

    export_sem = asyncio.Semaphore(tool_settings.export_concurrency)
    download_sem = asyncio.Semaphore(tool_settings.download_concurrency)
    completed = 0
    total = len(courses)

    async def guarded(course: Course) -> ExportResult:
        """Export one course under the export-concurrency limit and emit a progress event when it finishes."""
        nonlocal completed

        def on_status(msg: str) -> None:
            """Forward a per-course status message ("downloading", ...) to the job stream."""
            job.emit(
                "progress", course_id=course.id, course_code=course.course_code,
                status=msg, completed=completed, total=total,
                pct=round(completed * 100 / total),
            )

        async with export_sem:
            result = await service.export_one(
                canvas, course, raw_dir, download_sem,
                tool_settings.poll_interval, tool_settings.export_timeout_seconds,
                on_status=on_status,
            )
        completed += 1
        job.emit(
            "progress", course_id=course.id, course_code=course.course_code,
            status="done" if result.succeeded else "failed",
            completed=completed, total=total,
            pct=round(completed * 100 / total),
        )
        return result

    results: list[ExportResult] = list(await asyncio.gather(*[guarded(c) for c in courses]))

    succeeded = [r for r in results if r.succeeded]
    failed = [r for r in results if not r.succeeded]
    logger.info(
        "download_course_content: %d succeeded, %d failed (term %d)",
        len(succeeded), len(failed), term_id,
    )

    archive_filename: str | None = None
    if succeeded:
        job.emit("progress", message=f"Packing {len(succeeded)} course(s) into an encrypted archive...")
        archive_filename = tool_settings.output_zip_filename
        # Zipping a whole term can take minutes; run it off the event
        # loop so the rest of the dashboard stays responsive meanwhile.
        await asyncio.to_thread(
            service.write_archive, [r.path for r in succeeded], job_dir / archive_filename, password,
        )
    else:
        job.emit("warning", message="No courses succeeded — no archive was written.")

    # The archive supersedes the raw .imscc files; drop them now.
    shutil.rmtree(raw_dir, ignore_errors=True)

    if failed:
        job.emit(
            "warning",
            message=f"{len(failed)} course(s) failed to export — see the results for detail.",
        )

    return {
        "term_id": term_id,
        "total_courses": total,
        "succeeded": len(succeeded),
        "failed": len(failed),
        "courses": [_course_row(r) for r in results],
        "has_archive": archive_filename is not None,
        "archive_filename": archive_filename,
    }
