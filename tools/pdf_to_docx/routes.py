"""
routes.py

Mounted at ``/api/pdf_to_docx``. The only tool in this migration with no
Canvas involvement and no job/SSE machinery — conversion is fast enough
(and inherently single-file) that the reference tool's own synchronous
upload -> convert -> download shape is kept as-is, just moved onto a
FastAPI router instead of its own standalone app.

  POST /convert  — upload a PDF, get back the converted DOCX directly

Each request gets its own ``tempfile.mkdtemp()`` working directory (not
the reference's single shared ``converted/`` folder with UUID-named
files) so concurrent requests can never collide and nothing needs a
UUID scheme of its own; the directory is removed via a background task
once the response has been fully sent, or immediately if the request fails.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from elearning_shared import paths

from tools.pdf_to_docx.exceptions import ConversionError
from tools.pdf_to_docx.service import convert

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/pdf_to_docx", tags=["pdf_to_docx"])

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# The PDF spec allows a little junk before the "%PDF-" header, and real-world
# files from some generators have it, so look in the first KB rather than at byte 0.
_PDF_MAGIC = b"%PDF-"
_HEADER_WINDOW = 1024
_CHUNK_SIZE = 1024 * 1024

CONVERSION_FAILED_DETAIL = (
    "Could not convert this PDF. It may be damaged, password-protected, "
    "or not a real PDF."
)


def _cleanup(tmp_dir: str) -> None:
    """Remove the request's temp working directory. Never raises — a failed cleanup just leaves an orphaned temp dir for the OS to reap."""
    try:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        logger.warning("Failed to clean up temp dir %s", tmp_dir, exc_info=True)


async def _save_upload(file: UploadFile, dest: Path) -> int:
    """Copy the uploaded file to ``dest`` in 1 MB chunks so a large PDF is never held in memory all at once; returns the byte count."""
    size = 0
    with dest.open("wb") as out:
        while chunk := await file.read(_CHUNK_SIZE):
            out.write(chunk)
            size += len(chunk)
    return size


def _looks_like_pdf(path: Path) -> bool:
    """True when the file has a ``%PDF-`` header near its start — a cheap check that catches renamed Word/text files before pdf2docx sees them."""
    with path.open("rb") as f:
        return _PDF_MAGIC in f.read(_HEADER_WINDOW)


def _download_name(filename: str) -> str:
    """Build the DOCX download name from the uploaded PDF's name, dropping any folder path a browser sent along (e.g. ``C:\\Users\\me\\a.pdf`` -> ``a.docx``)."""
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem = base[: -len(".pdf")] if base.lower().endswith(".pdf") else Path(base).stem
    return (stem.strip() or "converted") + ".docx"


@router.post("/convert")
async def convert_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
) -> FileResponse:
    """Accept a single PDF upload and return the converted DOCX file directly; the whole tool is this one request."""
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    tmp_dir = tempfile.mkdtemp(prefix="pdf_to_docx_", dir=paths.temp_dir())
    input_path = Path(tmp_dir) / "input.pdf"
    output_path = Path(tmp_dir) / "output.docx"
    output_name = _download_name(file.filename)

    succeeded = False
    try:
        size = await _save_upload(file, input_path)
        if size == 0:
            raise HTTPException(status_code=400, detail="The uploaded file is empty.")
        if not _looks_like_pdf(input_path):
            raise HTTPException(status_code=400, detail="The uploaded file is not a valid PDF.")
        # pdf2docx is CPU-bound and can take minutes on a long document; running it
        # on the event loop would freeze every other request and SSE stream meanwhile.
        await asyncio.to_thread(convert, input_path, output_path)
        succeeded = True
    except HTTPException:
        raise
    except ConversionError:
        # The pdf2docx message includes the server-side temp path, so it is logged, not returned.
        logger.warning("PDF conversion failed for %r", file.filename, exc_info=True)
        raise HTTPException(status_code=500, detail=CONVERSION_FAILED_DETAIL)
    except Exception:
        logger.exception("Unexpected error during PDF conversion")
        raise HTTPException(status_code=500, detail="Conversion failed unexpectedly.")
    finally:
        if not succeeded:
            _cleanup(tmp_dir)

    background_tasks.add_task(_cleanup, tmp_dir)

    return FileResponse(
        path=output_path,
        filename=output_name,
        media_type=DOCX_MEDIA_TYPE,
    )
