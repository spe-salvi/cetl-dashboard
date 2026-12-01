"""
service.py

Thin wrapper around the pdf2docx library. Kept separate from the HTTP
layer (routes.py) so it stays trivially unit-testable without FastAPI's
UploadFile machinery.
"""

from __future__ import annotations

import logging
from pathlib import Path

from pdf2docx import Converter

from tools.pdf_to_docx.exceptions import ConversionError

logger = logging.getLogger(__name__)


def convert(input_path: Path, output_path: Path) -> None:
    """
    Convert a PDF file to DOCX.

    Raises ConversionError on failure, whether that happens constructing
    the Converter (e.g. a malformed/corrupt PDF) or during the actual
    .convert() call — both are wrapped in the same try/except, matching
    the reference tool's own documented fix (a Converter()-construction
    failure used to surface as a generic "conversion failed unexpectedly"
    instead of the more specific pdf2docx error text). Always closes the
    Converter if it was successfully opened.
    """
    logger.info("Converting %s -> %s", input_path.name, output_path.name)
    try:
        cv = Converter(str(input_path))
        try:
            cv.convert(str(output_path), start=0, end=None)
        finally:
            cv.close()
    except Exception as exc:
        raise ConversionError(f"pdf2docx failed: {exc}") from exc
    logger.info("Conversion complete: %s", output_path.name)
