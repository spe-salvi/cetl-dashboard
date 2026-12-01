"""Tests for the pdf_to_docx router — endpoint contracts, not pdf2docx conversion quality (covered in tools/pdf_to_docx/tests)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from api.main import app
from tools.pdf_to_docx import routes
from tools.pdf_to_docx.exceptions import ConversionError

client = TestClient(app)

URL = "/api/pdf_to_docx/convert"
PDF_BYTES = b"%PDF-1.4\n% fake body\n"


@pytest.fixture
def work_root(tmp_path, monkeypatch) -> Path:
    """Point the router's per-request temp dirs at an empty folder so tests can check what is left behind."""
    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.setattr(routes.paths, "temp_dir", lambda: root)
    return root


def _fake_convert(input_path: Path, output_path: Path) -> None:
    """Stand-in for pdf2docx that writes a recognizable DOCX payload."""
    output_path.write_bytes(b"fake docx bytes")


def _post(filename: str, content: bytes = PDF_BYTES, content_type: str = "application/pdf"):
    """Upload one file to the convert endpoint."""
    return client.post(URL, files={"file": (filename, content, content_type)})


def _disposition_filename(response) -> str:
    """Pull the download filename out of Content-Disposition, decoding the RFC 5987 ``filename*`` form when present."""
    header = response.headers["content-disposition"]
    if "filename*=utf-8''" in header:
        return unquote(header.split("filename*=utf-8''", 1)[1])
    return header.split('filename="', 1)[1].rstrip('"')


class TestConvertValidation:
    def test_rejects_non_pdf_extension(self, work_root):
        """A .txt upload is rejected with 400 before any temp dir is created."""
        response = _post("notes.txt", b"hello", "text/plain")
        assert response.status_code == 400
        assert "PDF" in response.json()["detail"]
        assert list(work_root.iterdir()) == []

    def test_rejects_missing_file(self):
        """Posting with no file field fails FastAPI validation with 422."""
        response = client.post(URL)
        assert response.status_code == 422

    def test_rejects_pdf_content_type_with_wrong_extension(self, work_root):
        """The extension, not the browser-declared content type, decides what is accepted."""
        response = _post("scan.docx", PDF_BYTES, "application/pdf")
        assert response.status_code == 400

    def test_rejects_file_with_no_extension(self, work_root):
        """A bare name with no .pdf suffix is rejected."""
        response = _post("README", PDF_BYTES)
        assert response.status_code == 400

    def test_rejects_empty_pdf_without_calling_converter(self, work_root):
        """A zero-byte .pdf gets a clear 400 and never reaches pdf2docx."""
        with patch("tools.pdf_to_docx.routes.convert") as mock_convert:
            response = _post("empty.pdf", b"")
        assert response.status_code == 400
        assert response.json()["detail"] == "The uploaded file is empty."
        mock_convert.assert_not_called()

    def test_rejects_renamed_non_pdf(self, work_root):
        """A Word/text file renamed to .pdf (no %PDF- header) gets a 400, not a 500."""
        with patch("tools.pdf_to_docx.routes.convert") as mock_convert:
            response = _post("sneaky.pdf", b"PK\x03\x04 this is really a zip")
        assert response.status_code == 400
        assert response.json()["detail"] == "The uploaded file is not a valid PDF."
        mock_convert.assert_not_called()

    def test_accepts_pdf_header_after_leading_junk(self, work_root):
        """A PDF with a few junk bytes before %PDF- (allowed by the spec) is still converted."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post("junk.pdf", b"\xef\xbb\xbf\r\n" + PDF_BYTES)
        assert response.status_code == 200

    def test_accepts_octet_stream_content_type(self, work_root):
        """Browsers sometimes label PDFs application/octet-stream; that is accepted."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post("report.pdf", PDF_BYTES, "application/octet-stream")
        assert response.status_code == 200

    def test_accepts_uppercase_extension(self, work_root):
        """REPORT.PDF is accepted and becomes REPORT.docx."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post("REPORT.PDF")
        assert response.status_code == 200
        assert _disposition_filename(response) == "REPORT.docx"


class TestConvertSuccess:
    def test_returns_docx_with_original_stem(self, work_root):
        """The converted bytes come back as a DOCX attachment named after the PDF."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post("report.pdf")

        assert response.status_code == 200
        assert response.content == b"fake docx bytes"
        assert "report.docx" in response.headers["content-disposition"]
        assert response.headers["content-disposition"].startswith("attachment")
        assert response.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )

    def test_converter_receives_exact_uploaded_bytes(self, work_root):
        """The PDF handed to the converter is byte-for-byte what the user uploaded."""
        seen = {}

        def capture(input_path, output_path):
            """Record the input file contents, then write a fake DOCX."""
            seen["bytes"] = input_path.read_bytes()
            _fake_convert(input_path, output_path)

        with patch("tools.pdf_to_docx.routes.convert", side_effect=capture):
            _post("report.pdf")
        assert seen["bytes"] == PDF_BYTES

    def test_large_upload_spanning_many_chunks_is_saved_intact(self, work_root):
        """A multi-megabyte upload (bigger than one read chunk) reaches the converter unchanged."""
        big = PDF_BYTES + bytes(range(256)) * (5 * 1024 * 1024 // 256)
        seen = {}

        def capture(input_path, output_path):
            """Record the size and tail of the saved input."""
            data = input_path.read_bytes()
            seen["size"], seen["tail"] = len(data), data[-256:]
            _fake_convert(input_path, output_path)

        with patch("tools.pdf_to_docx.routes.convert", side_effect=capture):
            response = _post("big.pdf", big)
        assert response.status_code == 200
        assert seen["size"] == len(big)
        assert seen["tail"] == big[-256:]

    def test_conversion_runs_off_the_event_loop(self, work_root):
        """pdf2docx runs in a worker thread so a long conversion can't freeze the rest of the dashboard."""
        seen = {}

        def capture(input_path, output_path):
            """Note whether an asyncio loop is running in this thread."""
            try:
                asyncio.get_running_loop()
                seen["on_loop"] = True
            except RuntimeError:
                seen["on_loop"] = False
            _fake_convert(input_path, output_path)

        with patch("tools.pdf_to_docx.routes.convert", side_effect=capture):
            response = _post("report.pdf")
        assert response.status_code == 200
        assert seen["on_loop"] is False


class TestDownloadFilename:
    @pytest.mark.parametrize(
        "upload_name, expected",
        [
            ("résumé.pdf", "résumé.docx"),
            ("日本語の資料.pdf", "日本語の資料.docx"),
            ("Ελληνικά – notes.pdf", "Ελληνικά – notes.docx"),
            ("syllabus 2026 (final).pdf", "syllabus 2026 (final).docx"),
        ],
    )
    def test_non_ascii_and_spaced_names_download_correctly(self, work_root, upload_name, expected):
        """Names outside Latin-1 (or with spaces) are sent via RFC 5987 ``filename*`` instead of crashing the response."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post(upload_name)
        assert response.status_code == 200
        response.headers["content-disposition"].encode("latin-1")  # must be a legal header value
        assert _disposition_filename(response) == expected

    @pytest.mark.parametrize(
        "upload_name",
        ["C:\\Users\\me\\Desktop\\report.pdf", "/home/me/report.pdf", "../../report.pdf"],
    )
    def test_folder_path_in_upload_name_is_dropped(self, work_root, upload_name):
        """A browser-supplied folder path never ends up in the download name."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post(upload_name)
        assert response.status_code == 200
        assert _disposition_filename(response) == "report.docx"

    def test_name_that_is_only_the_extension_gets_a_default(self, work_root):
        """An upload literally named '.pdf' downloads as converted.docx rather than '.docx'."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post(".pdf")
        assert response.status_code == 200
        assert _disposition_filename(response) == "converted.docx"


class TestConvertFailure:
    def test_conversion_error_returns_500_with_friendly_message(self, work_root):
        """A pdf2docx failure returns 500 with a plain-English message."""
        with patch(
            "tools.pdf_to_docx.routes.convert",
            side_effect=ConversionError("pdf2docx failed: corrupt PDF"),
        ):
            response = _post("bad.pdf")

        assert response.status_code == 500
        assert response.json()["detail"] == routes.CONVERSION_FAILED_DETAIL

    def test_conversion_error_does_not_leak_server_paths(self, work_root):
        """pdf2docx error text (which names the server temp file) is logged, never sent to the browser."""
        leaky = f"pdf2docx failed: Failed to open file '{work_root / 'pdf_to_docx_x' / 'input.pdf'}' as type pdf."
        with patch("tools.pdf_to_docx.routes.convert", side_effect=ConversionError(leaky)):
            response = _post("bad.pdf")
        assert response.status_code == 500
        assert str(work_root) not in response.text
        assert "input.pdf" not in response.text

    def test_unexpected_error_returns_generic_500(self, work_root):
        """Any other exception becomes a generic 500 message."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=RuntimeError("boom")):
            response = _post("bad.pdf")

        assert response.status_code == 500
        assert response.json()["detail"] == "Conversion failed unexpectedly."

    def test_corrupt_pdf_through_real_converter_returns_500(self, work_root):
        """A truncated PDF run through the real pdf2docx comes back as the friendly 500, not a crash."""
        response = _post("broken.pdf", b"%PDF-1.4\n1 0 obj\n<<")
        assert response.status_code == 500
        assert response.json()["detail"] == routes.CONVERSION_FAILED_DETAIL


class TestTempCleanup:
    def test_temp_dir_removed_after_successful_download(self, work_root):
        """The per-request working folder is deleted once the DOCX has been sent."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=_fake_convert):
            response = _post("report.pdf")
        assert response.status_code == 200
        assert list(work_root.iterdir()) == []

    def test_temp_dir_removed_after_conversion_error(self, work_root):
        """A failed conversion leaves no working folder behind."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=ConversionError("x")):
            _post("bad.pdf")
        assert list(work_root.iterdir()) == []

    def test_temp_dir_removed_after_unexpected_error(self, work_root):
        """An unexpected exception still cleans up the working folder."""
        with patch("tools.pdf_to_docx.routes.convert", side_effect=RuntimeError("boom")):
            _post("bad.pdf")
        assert list(work_root.iterdir()) == []

    @pytest.mark.parametrize("content", [b"", b"not a pdf at all"])
    def test_temp_dir_removed_after_upload_rejected(self, work_root, content):
        """Empty and non-PDF uploads, rejected after saving, leave nothing behind."""
        response = _post("bad.pdf", content)
        assert response.status_code == 400
        assert list(work_root.iterdir()) == []

    def test_concurrent_same_named_uploads_use_separate_dirs(self, work_root):
        """Two uploads of the same file name are converted in different folders, so they can't collide."""
        seen_dirs = []

        def capture(input_path, output_path):
            """Record which folder this conversion ran in."""
            seen_dirs.append(input_path.parent)
            _fake_convert(input_path, output_path)

        with patch("tools.pdf_to_docx.routes.convert", side_effect=capture):
            _post("same.pdf")
            _post("same.pdf")
        assert len(set(seen_dirs)) == 2


class TestDownloadName:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("a.pdf", "a.docx"),
            ("a.b.pdf", "a.b.docx"),
            ("dir\\sub\\a.PDF", "a.docx"),
            ("   .pdf", "converted.docx"),
        ],
    )
    def test_download_name(self, name, expected):
        """_download_name keeps inner dots, strips folders, and falls back for blank stems."""
        assert routes._download_name(name) == expected
