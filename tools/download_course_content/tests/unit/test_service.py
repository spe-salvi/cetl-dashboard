"""
Unit tests for download_course_content's service/canvas_ops layer.

CanvasClient calls are exercised against a real ``elearning_shared``
CanvasClient wired to ``httpx.MockTransport`` (matching the shared
client's own test convention — see
``shared/elearning_shared/tests/unit/clients/test_canvas_client.py``)
rather than a hand-rolled mock, so these tests also cover the
canvas_ops <-> shared-client integration itself.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient

from tools.download_course_content import canvas_ops, service
from tools.download_course_content.exceptions import ExportFailedError, ExportTimeoutError
from tools.download_course_content.models import Course

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105 — synthetic test token, not a credential


def _client(handler) -> CanvasClient:
    """Build a real CanvasClient whose HTTP calls are answered by `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real sleeps in poll_export's loop so timeout tests run instantly."""
    calls = {"n": 0}

    async def fake_sleep(_delay):
        calls["n"] += 1

    monkeypatch.setattr("tools.download_course_content.canvas_ops.asyncio.sleep", fake_sleep)
    return calls


# ── safe_filename ──────────────────────────────────────────────────────────

def test_safe_filename_strips_illegal_chars():
    """Characters Windows/macOS forbid in filenames become underscores."""
    assert service.safe_filename('Course: "Intro" to/stuff') == "Course_ _Intro_ to_stuff"


def test_safe_filename_collapses_whitespace():
    """Runs of whitespace collapse to a single space."""
    assert service.safe_filename("A   B") == "A B"


def test_safe_filename_truncates_at_150():
    """Very long names are cut to 150 characters."""
    assert len(service.safe_filename("x" * 200)) == 150


# ── canvas_ops.poll_export — the preserved timeout regression ──────────────

@pytest.mark.asyncio
async def test_poll_export_raises_on_timeout_instead_of_looping_forever(no_sleep):
    """
    Regression test for the reference's documented historical bug:
    poll_export() previously had no timeout (`while True`) and could
    hang an entire run forever on a stuck Canvas export. Canvas here
    always reports "queued" and never completes or fails — the call
    must raise ExportTimeoutError rather than hang.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"workflow_state": "queued"})

    canvas = _client(handler)

    with pytest.raises(ExportTimeoutError):
        await canvas_ops.poll_export(
            canvas, "/api/v1/progress/999", poll_interval=0.01, timeout_seconds=0.03,
        )

    # Confirms the loop actually iterated (and thus used the timeout
    # accounting) rather than raising immediately for some other reason.
    assert no_sleep["n"] >= 1


@pytest.mark.asyncio
async def test_poll_export_returns_on_completed():
    """A completed export ends polling without error."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"workflow_state": "completed"})

    canvas = _client(handler)
    await canvas_ops.poll_export(canvas, "/api/v1/progress/999", poll_interval=0, timeout_seconds=5)


@pytest.mark.asyncio
async def test_poll_export_raises_export_failed_error():
    """A failed export raises ExportFailedError carrying Canvas's message."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"workflow_state": "failed", "message": "bad export"})

    canvas = _client(handler)
    with pytest.raises(ExportFailedError, match="bad export"):
        await canvas_ops.poll_export(canvas, "/api/v1/progress/999", poll_interval=0, timeout_seconds=5)


# ── export_one ───────────────────────────────────────────────────────────

class _FakeCanvas:
    """Stand-in for CanvasClient — export_one only calls through canvas_ops, which is monkeypatched below."""


@pytest.mark.asyncio
async def test_export_one_success(monkeypatch, tmp_path):
    """A course whose every step succeeds returns a succeeded result with the downloaded file."""
    course = Course(id=101, name="Business Ethics", course_code="BUS-601")

    async def fake_start_export(canvas, course_id):
        return 999, "/api/v1/progress/999"

    async def fake_poll_export(canvas, progress_url, poll_interval, timeout_seconds):
        return None

    async def fake_get_export_url(canvas, course_id, export_id):
        return "https://s3.example.com/export.imscc"

    async def fake_download_file(canvas, url, destination):
        destination.touch()

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    monkeypatch.setattr(canvas_ops, "poll_export", fake_poll_export)
    monkeypatch.setattr(canvas_ops, "get_export_url", fake_get_export_url)
    monkeypatch.setattr(canvas_ops, "download_file", fake_download_file)

    result = await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
    )

    assert result.succeeded
    assert result.error is None
    assert result.path.exists()


@pytest.mark.asyncio
async def test_export_one_records_failure_on_canvas_api_error(monkeypatch, tmp_path):
    """A Canvas error while starting the export fails that course instead of raising."""
    from elearning_shared.exceptions import CanvasApiError

    async def fake_start_export(canvas, course_id):
        raise CanvasApiError("boom", status_code=500, is_transient=True)

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    course = Course(id=101, name="Business Ethics", course_code="BUS-601")

    result = await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
    )

    assert not result.succeeded
    assert "boom" in result.error


@pytest.mark.asyncio
async def test_export_one_records_failure_on_export_timeout(monkeypatch, tmp_path):
    """An export that never finishes fails that course with the timeout message."""
    async def fake_start_export(canvas, course_id):
        return 999, "/api/v1/progress/999"

    async def fake_poll_export(canvas, progress_url, poll_interval, timeout_seconds):
        raise ExportTimeoutError("timed out")

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    monkeypatch.setattr(canvas_ops, "poll_export", fake_poll_export)
    course = Course(id=101, name="Business Ethics", course_code="BUS-601")

    result = await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
    )

    assert not result.succeeded
    assert "timed out" in result.error


@pytest.mark.asyncio
async def test_export_one_calls_on_status(monkeypatch, tmp_path):
    """export_one reports its export and download stages through on_status."""
    async def fake_start_export(canvas, course_id):
        return 999, "/api/v1/progress/999"

    async def fake_poll_export(canvas, progress_url, poll_interval, timeout_seconds):
        return None

    async def fake_get_export_url(canvas, course_id, export_id):
        return "https://s3.example.com/export.imscc"

    async def fake_download_file(canvas, url, destination):
        destination.touch()

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    monkeypatch.setattr(canvas_ops, "poll_export", fake_poll_export)
    monkeypatch.setattr(canvas_ops, "get_export_url", fake_get_export_url)
    monkeypatch.setattr(canvas_ops, "download_file", fake_download_file)

    course = Course(id=101, name="Business Ethics", course_code="BUS-601")
    statuses = []

    await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
        on_status=statuses.append,
    )

    assert len(statuses) >= 2
    assert any("export" in s for s in statuses)
    assert any("download" in s for s in statuses)


# ── write_archive ────────────────────────────────────────────────────────

def test_write_archive_with_pyzipper_produces_encrypted_zip(tmp_path):
    """With pyzipper installed the archive is AES-encrypted and readable with the password."""
    import pyzipper

    src = tmp_path / "course.imscc"
    src.write_bytes(b"course content")
    output = tmp_path / "out" / "archive.zip"

    result = service.write_archive([src], output, "secretpw")

    assert result.exists()
    with pyzipper.AESZipFile(result) as zf:
        zf.setpassword(b"secretpw")
        assert zf.namelist() == ["course.imscc"]
        assert zf.read("course.imscc") == b"course content"


def test_write_archive_falls_back_to_plain_zip_without_pyzipper(tmp_path, monkeypatch):
    """Without pyzipper the archive falls back to a plain zip with the same contents."""
    import zipfile

    monkeypatch.setattr(service, "_HAS_PYZIPPER", False)

    src = tmp_path / "course.imscc"
    src.write_bytes(b"course content")
    output = tmp_path / "archive.zip"

    result = service.write_archive([src], output, "secretpw")

    assert result.exists()
    with zipfile.ZipFile(result) as zf:
        assert zf.namelist() == ["course.imscc"]
        assert zf.read("course.imscc") == b"course content"


# ── canvas_ops.get_courses ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_courses_requests_the_term_and_maps_rows():
    """get_courses asks the account's course list for the term and builds Course objects."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[
            {"id": 101, "name": "Business Ethics", "course_code": "BUS-601"},
        ])

    courses = await canvas_ops.get_courses(_client(handler), account_id=7, term_id=118)

    assert courses == [Course(id=101, name="Business Ethics", course_code="BUS-601")]
    assert seen[0].url.path == "/api/v1/accounts/7/courses"
    assert seen[0].url.params["enrollment_term_id"] == "118"


@pytest.mark.asyncio
async def test_get_courses_falls_back_when_course_code_is_null():
    """Regression: Canvas's null course_code becomes course_<id> instead of None (which broke /courses)."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[
            {"id": 5, "name": "No code", "course_code": None},
            {"id": 6, "name": "Missing code"},
        ])

    courses = await canvas_ops.get_courses(_client(handler), account_id=1, term_id=1)

    assert [c.course_code for c in courses] == ["course_5", "course_6"]


@pytest.mark.asyncio
async def test_get_courses_skips_rows_without_id_or_name():
    """Rows with no id or a null name are dropped rather than exported."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[
            {"id": 1, "name": None, "course_code": "X"},
            {"name": "orphan", "course_code": "Y"},
            {"id": 3, "name": "Keep me", "course_code": "Z"},
        ])

    courses = await canvas_ops.get_courses(_client(handler), account_id=1, term_id=1)

    assert [c.id for c in courses] == [3]


@pytest.mark.asyncio
async def test_get_courses_returns_empty_list_for_empty_term():
    """An empty term gives an empty list, not an error."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    assert await canvas_ops.get_courses(_client(handler), account_id=1, term_id=1) == []


# ── canvas_ops.start_export / get_export_url / download_file ─────────────

@pytest.mark.asyncio
async def test_start_export_posts_common_cartridge_request():
    """start_export POSTs export_type=common_cartridge and returns (id, progress_url)."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": 42, "progress_url": "https://canvas.test/api/v1/progress/9"})

    result = await canvas_ops.start_export(_client(handler), 101)

    assert result == (42, "https://canvas.test/api/v1/progress/9")
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/api/v1/courses/101/content_exports"
    assert b"export_type=common_cartridge" in seen[0].content


@pytest.mark.asyncio
async def test_start_export_forbidden_raises_canvas_api_error():
    """A 403 on starting an export surfaces as a non-transient CanvasApiError."""
    from elearning_shared.exceptions import CanvasApiError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

    with pytest.raises(CanvasApiError) as excinfo:
        await canvas_ops.start_export(_client(handler), 101)
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_poll_export_returns_when_completion_is_100():
    """Some progress objects report completion=100 before workflow_state flips; that counts as done."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"workflow_state": "running", "completion": 100})

    await canvas_ops.poll_export(_client(handler), "/api/v1/progress/1", poll_interval=0, timeout_seconds=5)


@pytest.mark.asyncio
async def test_get_export_url_returns_attachment_url():
    """get_export_url reads the attachment URL off the finished export."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/courses/101/content_exports/42"
        return httpx.Response(200, json={"attachment": {"url": "https://files.test/x.imscc"}})

    assert await canvas_ops.get_export_url(_client(handler), 101, 42) == "https://files.test/x.imscc"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{}, {"attachment": None}, {"attachment": {"url": None}}])
async def test_get_export_url_without_attachment_raises(body):
    """A finished export with no attachment URL raises CanvasApiError instead of returning None."""
    from elearning_shared.exceptions import CanvasApiError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with pytest.raises(CanvasApiError, match="no attachment URL"):
        await canvas_ops.get_export_url(_client(handler), 101, 42)


@pytest.mark.asyncio
async def test_download_file_writes_response_body_to_disk(tmp_path):
    """download_file streams the file's bytes to the destination path."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"imscc bytes")

    dest = tmp_path / "out" / "c.imscc"
    await canvas_ops.download_file(_client(handler), "https://files.test/c.imscc", dest)

    assert dest.read_bytes() == b"imscc bytes"


# ── export_one: more failure paths and output naming ─────────────────────

def _patch_happy_export(monkeypatch, download=None):
    """Patch canvas_ops so every step of export_one succeeds, with an optional custom download step."""

    async def fake_start_export(canvas, course_id):
        return 999, "/api/v1/progress/999"

    async def fake_poll_export(canvas, progress_url, poll_interval, timeout_seconds):
        return None

    async def fake_get_export_url(canvas, course_id, export_id):
        return "https://files.test/export.imscc"

    async def fake_download_file(canvas, url, destination):
        destination.write_bytes(b"x")

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    monkeypatch.setattr(canvas_ops, "poll_export", fake_poll_export)
    monkeypatch.setattr(canvas_ops, "get_export_url", fake_get_export_url)
    monkeypatch.setattr(canvas_ops, "download_file", download or fake_download_file)


@pytest.mark.asyncio
async def test_export_one_records_failure_on_network_error(monkeypatch, tmp_path):
    """A connection error during download fails just that course, without raising."""

    async def broken_download(canvas, url, destination):
        raise httpx.ConnectError("connection reset")

    _patch_happy_export(monkeypatch, download=broken_download)
    course = Course(id=7, name="Calc", course_code="MTH-151")

    result = await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
    )

    assert not result.succeeded
    assert "connection reset" in result.error


@pytest.mark.asyncio
async def test_export_one_reports_failed_status(monkeypatch, tmp_path):
    """On failure, on_status receives a 'failed: ...' message for the progress feed."""

    async def fake_start_export(canvas, course_id):
        raise ExportFailedError("Export failed: quota")

    monkeypatch.setattr(canvas_ops, "start_export", fake_start_export)
    statuses = []

    await service.export_one(
        _FakeCanvas(), Course(id=1, name="A", course_code="A"), tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
        on_status=statuses.append,
    )

    assert statuses[-1] == "failed: Export failed: quota"


@pytest.mark.asyncio
async def test_export_one_names_file_from_sanitized_code_name_and_id(monkeypatch, tmp_path):
    """The .imscc filename is '<code> - <name> - <id>.imscc' with illegal characters replaced."""
    _patch_happy_export(monkeypatch)
    course = Course(id=55, name="Théologie: Part 1/2", course_code="THE*101")

    result = await service.export_one(
        _FakeCanvas(), course, tmp_path,
        download_sem=asyncio.Semaphore(1), poll_interval=0, timeout_seconds=5,
    )

    assert result.path == tmp_path / "THE_101 - Théologie_ Part 1_2 - 55.imscc"
    assert result.path.exists()


def test_write_archive_packs_multiple_files_with_their_names(tmp_path):
    """Every input file appears in the archive under its own filename."""
    import pyzipper

    files = []
    for name in ("A - one - 1.imscc", "B - two - 2.imscc"):
        f = tmp_path / name
        f.write_bytes(name.encode())
        files.append(f)

    out = service.write_archive(files, tmp_path / "a.zip", "pw")

    with pyzipper.AESZipFile(out) as zf:
        zf.setpassword(b"pw")
        assert sorted(zf.namelist()) == ["A - one - 1.imscc", "B - two - 2.imscc"]


def test_write_archive_requires_the_password_to_read(tmp_path):
    """The archive is actually encrypted: reading with the wrong password fails."""
    import pyzipper

    src = tmp_path / "c.imscc"
    src.write_bytes(b"secret")
    out = service.write_archive([src], tmp_path / "a.zip", "rightpw")

    with pyzipper.AESZipFile(out) as zf:
        zf.setpassword(b"wrongpw")
        with pytest.raises(RuntimeError):
            zf.read("c.imscc")
