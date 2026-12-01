"""
Unit tests for tools.pdf_to_docx.service.convert.

Most tests mock pdf2docx.Converter — they are about our own
error-wrapping behavior, not pdf2docx's conversion quality. The
``TestRealConversion`` class runs the real library on small PDFs
generated on the fly with PyMuPDF (fully offline, well under a second).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import docx
import pymupdf
import pytest

from tools.pdf_to_docx.exceptions import ConversionError
from tools.pdf_to_docx.service import convert


def _make_pdf(path: Path, pages: list[str]) -> Path:
    """Write a simple PDF with one line of text per page."""
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 72), text, fontsize=12)
    doc.save(path)
    doc.close()
    return path


def _docx_text(path: Path) -> list[str]:
    """Return the non-empty paragraph texts of a DOCX file."""
    return [p.text for p in docx.Document(str(path)).paragraphs if p.text.strip()]


class TestConvertSuccess:
    def test_calls_convert_and_closes(self, tmp_path: Path):
        """The converter is opened on the input, converts every page to the output path, and is closed."""
        mock_cv = MagicMock()
        with patch("tools.pdf_to_docx.service.Converter", return_value=mock_cv) as mock_ctor:
            convert(tmp_path / "in.pdf", tmp_path / "out.docx")

        mock_ctor.assert_called_once_with(str(tmp_path / "in.pdf"))
        mock_cv.convert.assert_called_once_with(str(tmp_path / "out.docx"), start=0, end=None)
        mock_cv.close.assert_called_once()


class TestConvertFailureDuringConvert:
    def test_convert_failure_raises_conversion_error_and_still_closes(self, tmp_path: Path):
        """A failure inside .convert() becomes ConversionError and the converter is still closed."""
        mock_cv = MagicMock()
        mock_cv.convert.side_effect = RuntimeError("bad pdf structure")
        with patch("tools.pdf_to_docx.service.Converter", return_value=mock_cv):
            with pytest.raises(ConversionError, match="pdf2docx failed"):
                convert(tmp_path / "in.pdf", tmp_path / "out.docx")

        # Regression: close() must still be called even though convert() raised.
        mock_cv.close.assert_called_once()

    def test_original_exception_is_chained(self, tmp_path: Path):
        """The underlying pdf2docx exception is kept as __cause__ so logs show the real error."""
        mock_cv = MagicMock()
        original = RuntimeError("bad pdf structure")
        mock_cv.convert.side_effect = original
        with patch("tools.pdf_to_docx.service.Converter", return_value=mock_cv):
            with pytest.raises(ConversionError) as exc_info:
                convert(tmp_path / "in.pdf", tmp_path / "out.docx")
        assert exc_info.value.__cause__ is original


class TestConvertFailureDuringConstruction:
    def test_constructor_failure_raises_conversion_error(self, tmp_path: Path):
        """A Converter() constructor failure (corrupt PDF) surfaces as ConversionError, not a raw exception."""
        # Regression for the reference tool's documented fix: a
        # malformed/corrupt PDF that fails inside Converter()'s own
        # constructor (before .convert() is ever called) must still
        # surface as ConversionError("pdf2docx failed: ..."), not a
        # generic unwrapped exception.
        with patch("tools.pdf_to_docx.service.Converter", side_effect=RuntimeError("corrupt PDF")):
            with pytest.raises(ConversionError, match="pdf2docx failed: corrupt PDF"):
                convert(tmp_path / "in.pdf", tmp_path / "out.docx")


class TestRealConversion:
    def test_multi_page_pdf_keeps_every_page_in_order(self, tmp_path: Path):
        """A 12-page PDF converts to a DOCX holding all 12 pages' text in order."""
        pages = [f"Page {i} of the syllabus" for i in range(1, 13)]
        src = _make_pdf(tmp_path / "in.pdf", pages)
        out = tmp_path / "out.docx"

        convert(src, out)

        assert _docx_text(out) == pages

    def test_non_ascii_text_survives_conversion(self, tmp_path: Path):
        """Accented Latin text in the PDF comes through unchanged in the DOCX."""
        src = _make_pdf(tmp_path / "in.pdf", ["Résumé café naïve"])
        out = tmp_path / "out.docx"

        convert(src, out)

        assert _docx_text(out) == ["Résumé café naïve"]

    def test_non_ascii_file_paths_work(self, tmp_path: Path):
        """Input and output paths containing non-ASCII characters convert fine."""
        folder = tmp_path / "日本語"
        folder.mkdir()
        src = _make_pdf(folder / "résumé.pdf", ["hello"])
        out = folder / "résumé.docx"

        convert(src, out)

        assert out.exists()

    def test_empty_file_raises_conversion_error(self, tmp_path: Path):
        """A zero-byte file fails with ConversionError."""
        src = tmp_path / "empty.pdf"
        src.write_bytes(b"")
        with pytest.raises(ConversionError):
            convert(src, tmp_path / "out.docx")

    def test_garbage_bytes_raise_conversion_error(self, tmp_path: Path):
        """A non-PDF file with a .pdf name fails with ConversionError."""
        src = tmp_path / "fake.pdf"
        src.write_bytes(b"this is plain text, not a PDF")
        with pytest.raises(ConversionError):
            convert(src, tmp_path / "out.docx")

    def test_truncated_pdf_raises_conversion_error(self, tmp_path: Path):
        """A PDF cut off after its header fails with ConversionError."""
        src = tmp_path / "trunc.pdf"
        src.write_bytes(b"%PDF-1.4\n1 0 obj\n<<")
        with pytest.raises(ConversionError):
            convert(src, tmp_path / "out.docx")

    def test_password_protected_pdf_raises_conversion_error(self, tmp_path: Path):
        """An encrypted PDF (no password supplied) fails with ConversionError."""
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "secret")
        src = tmp_path / "locked.pdf"
        doc.save(src, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="owner")
        doc.close()

        with pytest.raises(ConversionError):
            convert(src, tmp_path / "out.docx")
