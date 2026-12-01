"""
routes.py

Mounted at ``/api/lpi_management``.

  POST /run — upload Section Master (required) + Nat Sci Core list
              (required) + N historical evaluation CSVs (optional),
              run the full 5-step pipeline, and return a single zip
              archive containing the 3 location-split Request List CSVs
              plus the multi-instructor manual-review .xlsx (only
              included if non-empty) — all in one synchronous
              request/response.

DESIGN DECISION 1 — SYNC, NOT JOB/SSE
------------------------------------------
Every other Canvas-touching tool in this migration uses the
elearning_shared.jobs.JobRegistry/SSE pattern. This pipeline's ONLY
Canvas call is one bulk concurrent instructor-name lookup
(canvas_ops.fetch_instructor_names), bounded by
canvas_ops.DEFAULT_MAX_CONCURRENCY (20) — a term's Section Master tops
out at a few hundred distinct instructors, so even a slow Canvas
instance finishes this in a few seconds, not minutes. There is no
per-item progress worth streaming (a single asyncio.gather batch, not
a long paginated crawl), so this tool stays fully synchronous, like
pdf_to_docx — the one other tool in this migration with no job/SSE
machinery — rather than adding job/SSE complexity a request this fast
doesn't need. Because of this, there is no orchestration.py, no
job-based test artifact to ignore, and no progress endpoint.

DESIGN DECISION 2 — ONE ZIP ARCHIVE, NOT 4 SEPARATE DOWNLOADS
--------------------------------------------------------------
The pipeline produces up to 4 files (3 location-split CSVs + optionally
1 multi-instructor-review xlsx). Zipped into one archive, matching
download_course_content's/gradebook_export's single-archive-download
pattern, rather than delete_inactive's multiple-download-links pattern
— delete_inactive's shape fits a job that already has a job_id to hang
separate /download and /rollback endpoints off of; this tool has no
job at all (see decision 1), so there's no natural id to key 4 separate
endpoints off of without inventing one. A single zip returned directly
from the one POST is the simpler fit for a synchronous request/response
tool, and IASystems users already expect to upload the location CSVs
separately anyway — unzipping locally before those 3 separate uploads
is a minor, one-time step.

DESIGN DECISION 3 — UPLOADED-FILE VALIDATION / OPTIONALITY
--------------------------------------------------------------
- ``section_master``: effectively required, but may come from either
  this request's upload OR persistent storage (see DESIGN DECISION 4) —
  422 only if neither is present.
- ``nat_sci_core``: same — this request's upload OR persistent storage,
  422 only if neither is present.
- ``history_files``: OPTIONAL, same as before. The reference's own
  load_evaluation_history() explicitly handles "no files matched the
  glob" as a warning-and-empty-DataFrame case, not an error — every
  On-Ground/Hybrid section then falls through to
  config.NO_MATCH_FORM ("X"). Any history files uploaded with this
  request are used ALONGSIDE whatever's in persistent storage (not
  instead of it) — a one-off extra term for this run only, without
  disturbing what's saved. A stored file and an uploaded file sharing
  the same filename: the upload wins for this run.

DESIGN DECISION 4 — PERSISTENT STORAGE FOR THE THREE INPUT FILES
------------------------------------------------------------------
Nat Sci Core, Section Master, and the historical evaluation CSVs rarely
change run to run (Section Master changes once per refresh; the other
two barely ever), so re-attaching them to every single POST /run was
pure friction. tools/lpi_management/storage.py gives each a durable home
on disk with its own list/upload/delete endpoints (below); POST /run now
takes section_master/nat_sci_core as OPTIONAL uploads, falling back to
whatever's stored, and merges any uploaded history_files with the stored
set. A one-off run can still override by attaching a different file
without touching what's saved; saving for future runs is the separate,
explicit POST to /files/....

See docs/HISTORY.md's session log for the full writeup of the design
decisions plus which reference app/*.py scripts were confirmed
dead/unreachable and not ported.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from api.dependencies import get_canvas
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.lpi_management import storage
from tools.lpi_management.canvas_ops import DEFAULT_MAX_CONCURRENCY
from tools.lpi_management.config import (
    MULTI_INSTRUCTOR_REVIEW_FILENAME,
    REQUEST_LIST_GAMING_FILENAME,
    REQUEST_LIST_ON_GROUND_FILENAME,
    REQUEST_LIST_ONLINE_FILENAME,
)
from tools.lpi_management.core.output_split import split_request_list_by_location
from tools.lpi_management.core.request_list import load_nat_sci_core_codes
from tools.lpi_management.ingestion.eval_history import load_one_term_file
from tools.lpi_management.ingestion.section_master import load_section_master
from tools.lpi_management.pipeline import run_pipeline
from tools.lpi_management.schemas import StoredFileOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/lpi_management", tags=["lpi_management"])

_SPLIT_FILENAMES = {
    "Gaming": REQUEST_LIST_GAMING_FILENAME,
    "Online": REQUEST_LIST_ONLINE_FILENAME,
    "On-Ground": REQUEST_LIST_ON_GROUND_FILENAME,
}


def _to_out(f: storage.StoredFile) -> StoredFileOut:
    """Convert storage's internal record into the API response model."""
    return StoredFileOut(name=f.name, size_bytes=f.size_bytes, uploaded_at=f.uploaded_at)


# --- Persistent file storage -------------------------------------------

@router.get("/files")
async def list_files():
    """Everything currently stored: nat_sci_core, section_master (each nullable), and history[]."""
    nat_sci_core = storage.get_nat_sci_core_info()
    section_master = storage.get_section_master_info()
    return {
        "nat_sci_core": _to_out(nat_sci_core) if nat_sci_core else None,
        "section_master": _to_out(section_master) if section_master else None,
        "history": [_to_out(f) for f in storage.list_history_files()],
    }


@router.post("/files/nat_sci_core")
async def upload_nat_sci_core(file: UploadFile = File(...)) -> StoredFileOut:
    """Validate and save the Nat Sci Core list for future runs; 422 if it can't be parsed."""
    try:
        data = await file.read()
        load_nat_sci_core_codes(io.BytesIO(data))  # validate before persisting
    except Exception as exc:
        logger.exception("Rejected Nat Sci Core upload")
        raise HTTPException(status_code=422, detail=f"Couldn't read Nat Sci Core file: {exc}")
    return _to_out(storage.save_nat_sci_core(data))


@router.delete("/files/nat_sci_core")
async def delete_nat_sci_core():
    """Remove the stored Nat Sci Core list (succeeds even if nothing was stored)."""
    storage.delete_nat_sci_core()
    return {"deleted": True}


@router.post("/files/section_master")
async def upload_section_master(file: UploadFile = File(...)) -> StoredFileOut:
    """Validate and save the Section Master for future runs; 422 if it can't be parsed."""
    try:
        data = await file.read()
        load_section_master(io.BytesIO(data))  # validate before persisting
    except Exception as exc:
        logger.exception("Rejected Section Master upload")
        raise HTTPException(status_code=422, detail=f"Couldn't read Section Master file: {exc}")
    return _to_out(storage.save_section_master(data))


@router.delete("/files/section_master")
async def delete_section_master():
    """Remove the stored Section Master (succeeds even if nothing was stored)."""
    storage.delete_section_master()
    return {"deleted": True}


@router.post("/files/history")
async def upload_history_files(files: list[UploadFile] = File(...)) -> list[StoredFileOut]:
    """
    Validate and save one or more historical evaluation CSVs, each under its own filename.

    Every file is parsed before any is saved, so one bad CSV rejects the
    whole upload with a 422 instead of leaving a file stored that would
    break every later run.
    """
    pending: list[tuple[str, bytes]] = []
    for f in files:
        if f is None or not f.filename:
            continue
        data = await f.read()
        try:
            load_one_term_file(io.BytesIO(data), f.filename)
        except Exception as exc:
            logger.exception("Rejected history upload %s", f.filename)
            raise HTTPException(
                status_code=422, detail=f"Couldn't read history file {f.filename!r}: {exc}"
            )
        pending.append((f.filename, data))
    return [_to_out(storage.save_history_file(name, data)) for name, data in pending]


@router.delete("/files/history/{filename}")
async def delete_history_file(filename: str):
    """Remove one stored history CSV by name; 404 if no such file is stored."""
    deleted = storage.delete_history_file(filename)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"No stored history file named {filename!r}.")
    return {"deleted": True}


# --- Run -----------------------------------------------------------------

@router.post("/run")
async def run(
    section_master: UploadFile | None = File(default=None),
    nat_sci_core: UploadFile | None = File(default=None),
    history_files: list[UploadFile] = File(default=[]),
    canvas: CanvasClient = Depends(get_canvas),
) -> StreamingResponse:
    """
    Run the full LPI Management pipeline and return a zip of the results.

    section_master/nat_sci_core are optional uploads here -- if omitted,
    this falls back to whatever's in persistent storage (see DESIGN
    DECISION 4 above); 422 if neither an upload nor a stored file is
    available. Any uploaded history_files are merged with the stored set
    for this run (upload wins on a filename collision), without changing
    what's saved.
    """
    if section_master is not None and section_master.filename:
        section_master_bytes = await section_master.read()
    else:
        stored_path = storage.get_section_master_path()
        if stored_path is None:
            raise HTTPException(
                status_code=422,
                detail="No Section Master file was uploaded, and none is stored. "
                "Upload one with this run or save one under Stored Files.",
            )
        section_master_bytes = stored_path.read_bytes()

    try:
        section_master_result = load_section_master(io.BytesIO(section_master_bytes))
    except Exception as exc:
        logger.exception("Failed to parse Section Master")
        raise HTTPException(status_code=422, detail=f"Couldn't read Section Master file: {exc}")

    if nat_sci_core is not None and nat_sci_core.filename:
        nat_sci_core_bytes = await nat_sci_core.read()
    else:
        stored_path = storage.get_nat_sci_core_path()
        if stored_path is None:
            raise HTTPException(
                status_code=422,
                detail="No Nat Sci Core file was uploaded, and none is stored. "
                "Upload one with this run or save one under Stored Files.",
            )
        nat_sci_core_bytes = stored_path.read_bytes()

    try:
        nat_sci_core_codes = load_nat_sci_core_codes(io.BytesIO(nat_sci_core_bytes))
    except Exception as exc:
        logger.exception("Failed to parse Nat Sci Core")
        raise HTTPException(status_code=422, detail=f"Couldn't read Nat Sci Core file: {exc}")

    # Merge stored history files with any uploaded this run; an uploaded
    # file wins over a stored one with the same name for this run only.
    history_by_name: dict[str, io.BytesIO] = {
        p.name: io.BytesIO(p.read_bytes()) for p in storage.get_history_paths()
    }
    for f in history_files or []:
        if f is None or not f.filename:
            continue
        data = await f.read()
        # Check it here, as /files/history does, so a bad CSV is a 422 that
        # names the file rather than a 500 from inside the pipeline.
        try:
            load_one_term_file(io.BytesIO(data), f.filename)
        except Exception as exc:
            logger.exception("Rejected history file %s attached to a run", f.filename)
            raise HTTPException(
                status_code=422, detail=f"Couldn't read history file {f.filename!r}: {exc}"
            )
        history_by_name[f.filename] = io.BytesIO(data)
    history_tuples = list(history_by_name.items())

    try:
        result = await run_pipeline(
            section_master_result,
            nat_sci_core_codes,
            history_tuples,
            canvas=canvas,
            canvas_max_concurrency=DEFAULT_MAX_CONCURRENCY,
        )
    except CanvasApiError as exc:
        logger.exception("Canvas lookup failed during LPI Management run")
        raise HTTPException(status_code=502, detail=f"Canvas API error: {exc}")
    except Exception as exc:
        logger.exception("LPI Management pipeline failed unexpectedly")
        raise HTTPException(status_code=500, detail=f"Pipeline failed: {exc}")

    split = split_request_list_by_location(result.request_list)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for category, df in split.items():
            zf.writestr(_SPLIT_FILENAMES[category], df.to_csv(index=False))

        if len(result.multi_instructor_review) > 0:
            xlsx_buffer = io.BytesIO()
            result.multi_instructor_review.to_excel(
                xlsx_buffer, index=False, sheet_name="Needs Review"
            )
            zf.writestr(MULTI_INSTRUCTOR_REVIEW_FILENAME, xlsx_buffer.getvalue())

    buffer.seek(0)

    summary = {
        "request_list_rows": len(result.request_list),
        "gaming_rows": len(split["Gaming"]),
        "online_rows": len(split["Online"]),
        "on_ground_rows": len(split["On-Ground"]),
        "multi_instructor_sections": int(result.multi_instructor_review["SIS_ID"].nunique())
        if len(result.multi_instructor_review) > 0
        else 0,
        "multi_instructor_rows": len(result.multi_instructor_review),
    }
    logger.info("lpi_management run complete: %s", summary)

    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="lpi_management_request_lists.zip"',
            "X-Lpi-Summary": json.dumps(summary),
            "Access-Control-Expose-Headers": "X-Lpi-Summary, Content-Disposition",
        },
    )
