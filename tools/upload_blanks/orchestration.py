"""
The background job behind "Upload blanks".

``run_upload_blanks`` re-reads the plan from Canvas at upload time and
uploads a blank PDF for each student who is **both** in the preview the
user confirmed **and** still needs one now:

- someone who submitted (or left the course) since the preview is skipped
  and reported, as in the original tool;
- someone who became eligible after the preview (e.g. newly enrolled) is
  NOT uploaded for, because the user never saw them; the run reports how
  many, so a fresh preview can include them.

**Canvas writes:** one file upload + one submission per uploaded student.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from elearning_shared.metrics import RunMetrics

from tools.upload_blanks.exceptions import UploadError
from tools.upload_blanks.service import (
    UploadBlanksService,
    make_blank_pdf,
    upload_blank_for_student,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


def _row(student: dict, status: str, detail: str | None = None, submitted_at: str | None = None) -> dict:
    """One results row for a student."""
    return {
        "student_id": student["id"], "name": student.get("name"),
        "sortable_name": student.get("sortable_name"), "sis_user_id": student.get("sis_user_id"),
        "login_id": student.get("login_id"), "status": status, "detail": detail,
        "submitted_at": submitted_at,
    }


async def run_upload_blanks(job: Job, request_data: dict, *, canvas: CanvasClient) -> dict:
    """
    Upload blanks for the previewed students who still need one.

    Returns ``{"rows": [...], "stats": {...}, "metrics": {...}}``; a row's
    ``status`` is ``uploaded``, ``failed`` or ``skipped``.
    """
    metrics = RunMetrics()
    metrics.register_canvas_client(canvas)

    course_id = int(request_data["course_id"])
    assignment_id = int(request_data["assignment_id"])
    previewed = {int(i) for i in request_data["student_ids"]}
    omit = {int(i) for i in request_data.get("omit_ids") or []}
    concurrency = int(request_data.get("concurrency") or DEFAULT_CONCURRENCY)

    svc = UploadBlanksService(canvas, account_id=settings.canvas_account_id)

    job.emit("start", message="Checking who still needs a blank...")
    plan = await svc.build_plan(course_id, assignment_id, omit)

    current_ids = {s["id"] for s in plan["targets"]}
    submitted_ids = {s["id"] for s in plan["already_submitted"]}
    known = {s["id"]: s for group in ("targets", "already_submitted", "omitted") for s in plan[group]}

    targets = [s for s in plan["targets"] if s["id"] in previewed]
    rows: list[dict] = []
    for sid in sorted(previewed - current_ids):
        student = known.get(sid, {"id": sid})
        reason = ("Submitted since the preview" if sid in submitted_ids
                  else "Omitted" if sid in omit
                  else "No longer an active student in the course")
        rows.append(_row(student, "skipped", reason))
    not_previewed = len(current_ids - previewed)

    pdf_bytes = make_blank_pdf()
    semaphore = asyncio.Semaphore(concurrency)
    total = len(targets)
    completed = 0

    async def upload_one(student: dict) -> dict:
        """Upload one student's blank while holding a semaphore slot, then report progress."""
        nonlocal completed
        async with semaphore:
            try:
                sub = await upload_blank_for_student(canvas, course_id, assignment_id, student["id"], pdf_bytes)
                row = _row(student, "uploaded", submitted_at=sub.get("submitted_at"))
            except (CanvasApiError, UploadError, httpx.TransportError) as exc:
                logger.warning("upload_blanks: student %s failed: %s", student["id"], exc)
                row = _row(student, "failed", str(exc))
        completed += 1
        job.emit(
            "progress", completed=completed, total=total, pct=round(completed * 100 / total),
            desc=f"Uploading blanks ({completed}/{total})",
        )
        return row

    if targets:
        job.emit("progress", completed=0, total=total, pct=0, desc=f"Uploading blanks (0/{total})")
        rows = list(await asyncio.gather(*[upload_one(s) for s in targets])) + rows

    counts = {status: sum(1 for r in rows if r["status"] == status) for status in ("uploaded", "failed", "skipped")}
    stats = {
        "course_id": course_id,
        "assignment": plan["assignment"],
        "student_count": plan["student_count"],
        "already_submitted": len(plan["already_submitted"]),
        "omitted": len(plan["omitted"]),
        "not_previewed": not_previewed,
        "counts": counts,
    }
    metrics.record("uploaded", counts["uploaded"])
    metrics.record("failed", counts["failed"])

    logger.info(
        "upload_blanks %s complete: course=%s assignment=%s counts=%s not_previewed=%s",
        job.id, course_id, assignment_id, counts, not_previewed,
    )
    if counts["failed"]:
        job.emit("warning", message=f"{counts['failed']} upload(s) failed. See the results for detail.")
    if not_previewed:
        job.emit(
            "warning",
            message=f"{not_previewed} student(s) became eligible after the preview and were not "
                    "uploaded for. Run a new preview to include them.",
        )

    return {"rows": rows, "stats": stats, "metrics": metrics.snapshot()}
