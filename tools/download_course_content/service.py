"""
Per-course export step and archive-writing for download_course_content.

Ported from the reference's ``app/service.py``, with the Canvas calls
swapped from the reference's own client to ``canvas_ops.py``'s
shared-client-based functions, and a module-level ``TMP_DIR`` constant
replaced by a ``tmp_dir`` argument passed in per run — each job gets
its own temp directory (see ``orchestration.py``), never the
reference's single shared ``canvas_export_tmp/``.
"""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Callable, Optional

from elearning_shared.clients.canvas_client import CanvasClient

from tools.download_course_content import canvas_ops
from tools.download_course_content.models import Course, ExportResult

logger = logging.getLogger(__name__)

try:
    import pyzipper
    _HAS_PYZIPPER = True
except ImportError:  # pragma: no cover - exercised via the fallback-branch test with monkeypatch
    _HAS_PYZIPPER = False
    logger.warning("pyzipper not installed — archive will be unencrypted.")


def safe_filename(name: str) -> str:
    """Sanitize a string for use as a filename: strips characters illegal on Windows/macOS, collapses whitespace, and truncates to 150 chars."""
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    return re.sub(r"\s+", " ", name).strip()[:150]


async def export_one(
    canvas: CanvasClient,
    course: Course,
    tmp_dir: Path,
    download_sem,
    poll_interval: float,
    timeout_seconds: float,
    on_status: Optional[Callable[[str], None]] = None,
) -> ExportResult:
    """
    Run the full export pipeline for a single course: trigger export ->
    poll (bounded) -> download .imscc to tmp_dir. Called once per course
    by the orchestrator. Never raises for a Canvas or network problem:
    any error is returned as a failed ExportResult so the rest of the
    term carries on.
    """

    def status(msg: str) -> None:
        """Report a status update for this course to on_status (if provided) and the debug log."""
        if on_status:
            on_status(msg)
        logger.debug("%s: %s", course.course_code, msg)

    try:
        status("starting export")
        export_id, progress_url = await canvas_ops.start_export(canvas, course.id)

        status("waiting for Canvas export")
        await canvas_ops.poll_export(canvas, progress_url, poll_interval, timeout_seconds)

        download_url = await canvas_ops.get_export_url(canvas, course.id, export_id)

        code = safe_filename(course.course_code)
        name = safe_filename(course.name)
        filename = f"{code} - {name} - {course.id}.imscc"
        destination = tmp_dir / filename

        status("downloading")
        async with download_sem:
            await canvas_ops.download_file(canvas, download_url, destination)

        logger.info("Exported: %s", course.course_code)
        status("done")
        return ExportResult(course=course, path=destination)

    except Exception as exc:
        logger.error("FAILED %s (id=%d): %s", course.course_code, course.id, exc)
        status(f"failed: {exc}")
        return ExportResult(course=course, path=None, error=str(exc))


def write_archive(files: list[Path], output_path: Path, password: str) -> Path:
    """
    Pack the given files into a single output zip at output_path.
    Uses AES-256 encryption via pyzipper if it's installed; otherwise
    falls back to a plain (unencrypted) zip, logging a warning. Does
    not delete the source files.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pw = password.encode("utf-8")

    if _HAS_PYZIPPER:
        with pyzipper.AESZipFile(
            output_path, "w",
            compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(pw)
            for f in files:
                zf.write(f, arcname=f.name)
    else:
        logger.warning("Writing unencrypted archive — install pyzipper for production use.")
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, arcname=f.name)

    size_kb = output_path.stat().st_size // 1024
    logger.info("Archive written: %s (%d KB, %d files).", output_path, size_kb, len(files))
    return output_path.resolve()
