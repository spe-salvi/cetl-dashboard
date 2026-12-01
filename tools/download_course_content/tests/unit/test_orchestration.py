"""Unit tests for download_course_content's orchestration layer: the run pipeline, its events, and temp-folder cleanup."""

from __future__ import annotations

import asyncio
import json

import pyzipper
import pytest

from elearning_shared.exceptions import CanvasApiError, ConfigError
from elearning_shared.jobs import Job

from tools.download_course_content import orchestration, workspaces
from tools.download_course_content.models import Course, ExportResult


class _FakeCanvas:
    """Stand-in for CanvasClient — every Canvas call is monkeypatched at the canvas_ops/service level."""


@pytest.fixture(autouse=True)
def tool_env(monkeypatch, tmp_path):
    """Give every test a password, a private temp parent folder, and an empty workspace registry."""
    monkeypatch.setenv("ZIP_PASSWORD", "secretpw")
    monkeypatch.delenv("OUTPUT_ZIP", raising=False)
    temp_parent = tmp_path / "jobs"
    temp_parent.mkdir()
    monkeypatch.setattr(orchestration.paths, "temp_dir", lambda: temp_parent)
    monkeypatch.setattr(workspaces, "_WORKSPACES", {})
    return temp_parent


def _events(job: Job) -> list:
    """Drain and return every event the run emitted onto the job's queue."""
    out = []
    while not job._queue.empty():
        ev = job._queue.get_nowait()
        if ev is not None:
            out.append(ev)
    return out


def _patch_courses(monkeypatch, courses):
    """Make canvas_ops.get_courses return ``courses`` and record the term it was asked for."""
    seen = {}

    async def fake_get_courses(canvas, account_id, term_id):
        """Fake course listing."""
        seen["account_id"] = account_id
        seen["term_id"] = term_id
        return courses

    monkeypatch.setattr(orchestration.canvas_ops, "get_courses", fake_get_courses)
    return seen


def _patch_export(monkeypatch, fail_ids=()):
    """Make export_one write a small fake .imscc per course, failing the ids in ``fail_ids``."""

    async def fake_export_one(canvas, course, tmp_dir, download_sem, poll_interval, timeout_seconds, on_status=None):
        """Fake per-course export."""
        if on_status:
            on_status("downloading")
        if course.id in fail_ids:
            return ExportResult(course=course, path=None, error="403 Forbidden")
        dest = tmp_dir / f"{course.course_code}.imscc"
        dest.write_bytes(f"content of {course.id}".encode())
        return ExportResult(course=course, path=dest)

    monkeypatch.setattr(orchestration.service, "export_one", fake_export_one)


COURSES = [
    Course(id=1, name="Intro to Theology", course_code="THE-101"),
    Course(id=2, name="Business Ethics", course_code="BUS-601"),
    Course(id=3, name="Calculus", course_code="MTH-151"),
]


@pytest.mark.asyncio
async def test_no_courses_found_writes_no_archive_and_leaves_no_temp_folder(monkeypatch, tool_env):
    """An empty term finishes with has_archive False and its temp folder already gone."""
    _patch_courses(monkeypatch, [])
    job = Job(id="j-empty", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    assert result["total_courses"] == 0
    assert result["has_archive"] is False
    assert result["archive_filename"] is None
    assert list(tool_env.iterdir()) == []
    assert workspaces.get("j-empty") is None
    assert any(e.type == "warning" and "No courses" in e.data["message"] for e in _events(job))


@pytest.mark.asyncio
async def test_zero_successes_writes_no_archive(monkeypatch, tool_env):
    """When every course fails, write_archive is never called and the temp folder is removed."""
    _patch_courses(monkeypatch, COURSES[:2])
    _patch_export(monkeypatch, fail_ids={1, 2})

    def spy_write_archive(files, output_path, password):
        """write_archive must not run when nothing succeeded."""
        raise AssertionError("write_archive should not be called when nothing succeeded")

    monkeypatch.setattr(orchestration.service, "write_archive", spy_write_archive)

    job = Job(id="j-none", tool="download_course_content")
    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    assert result["succeeded"] == 0
    assert result["failed"] == 2
    assert result["has_archive"] is False
    assert list(tool_env.iterdir()) == []


@pytest.mark.asyncio
async def test_successful_run_writes_encrypted_archive_of_succeeded_courses_only(monkeypatch, tool_env):
    """Only succeeded courses are packed; the archive opens with ZIP_PASSWORD and raw files are gone."""
    _patch_courses(monkeypatch, COURSES)
    _patch_export(monkeypatch, fail_ids={2})
    job = Job(id="j-ok", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    assert result["has_archive"] is True
    assert result["archive_filename"] == "canvas_course_backups.zip"
    job_dir = workspaces.get("j-ok")
    assert job_dir is not None
    assert not (job_dir / "raw").exists()
    with pyzipper.AESZipFile(job_dir / "canvas_course_backups.zip") as zf:
        zf.setpassword(b"secretpw")
        assert sorted(zf.namelist()) == ["MTH-151.imscc", "THE-101.imscc"]
        assert zf.read("THE-101.imscc") == b"content of 1"


@pytest.mark.asyncio
async def test_result_has_per_course_rows_and_counts(monkeypatch):
    """The result lists every course with its outcome, plus succeeded/failed totals."""
    _patch_courses(monkeypatch, COURSES)
    _patch_export(monkeypatch, fail_ids={2})
    job = Job(id="j-rows", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    assert (result["total_courses"], result["succeeded"], result["failed"]) == (3, 2, 1)
    row = next(r for r in result["courses"] if r["course_id"] == 2)
    assert row == {
        "course_id": 2, "course_code": "BUS-601", "course_name": "Business Ethics",
        "succeeded": False, "error": "403 Forbidden",
    }


@pytest.mark.asyncio
async def test_result_contains_no_server_paths(monkeypatch, tool_env):
    """The result is sent to browsers, so it must not mention the temp folder or archive path."""
    _patch_courses(monkeypatch, COURSES[:1])
    _patch_export(monkeypatch)
    job = Job(id="j-paths", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    dumped = json.dumps(result)
    assert str(tool_env) not in dumped
    assert str(tool_env).replace("\\", "\\\\") not in dumped
    assert "job_dir" not in result and "archive_path" not in result


@pytest.mark.asyncio
async def test_progress_events_count_completed_courses(monkeypatch):
    """Each finished course emits a done/failed progress event with completed, total and pct."""
    _patch_courses(monkeypatch, COURSES[:2])
    _patch_export(monkeypatch, fail_ids={2})
    job = Job(id="j-progress", tool="download_course_content")

    await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    events = _events(job)
    assert events[0].type == "start"
    finals = [e.data for e in events if e.type == "progress" and e.data.get("status") in ("done", "failed")]
    assert [(d["course_id"], d["status"]) for d in finals] == [(1, "done"), (2, "failed")]
    assert [(d["completed"], d["total"], d["pct"]) for d in finals] == [(1, 2, 50), (2, 2, 100)]
    assert any(e.data.get("status") == "downloading" for e in events)
    assert any(e.type == "warning" and "1 course(s) failed" in e.data["message"] for e in events)


@pytest.mark.asyncio
async def test_term_id_falls_back_to_canvas_term_id(monkeypatch):
    """With no term_id in the request, the run uses CANVAS_TERM_ID."""
    monkeypatch.setenv("CANVAS_TERM_ID", "117")
    seen = _patch_courses(monkeypatch, [])
    job = Job(id="j-term", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=None, canvas=_FakeCanvas(), account_id=5,
    )

    assert seen == {"account_id": 5, "term_id": 117}
    assert result["term_id"] == 117


@pytest.mark.asyncio
async def test_missing_term_raises_value_error(monkeypatch):
    """No term_id and no CANVAS_TERM_ID fails the job with a clear message."""
    monkeypatch.delenv("CANVAS_TERM_ID", raising=False)
    job = Job(id="j-noterm", tool="download_course_content")

    with pytest.raises(ValueError, match="CANVAS_TERM_ID"):
        await orchestration.run_download_course_content(
            job, term_id=None, canvas=_FakeCanvas(), account_id=1,
        )


@pytest.mark.asyncio
async def test_missing_zip_password_fails_before_any_canvas_call(monkeypatch, tool_env):
    """Regression: a missing ZIP_PASSWORD used to surface only after the whole term was exported."""
    monkeypatch.delenv("ZIP_PASSWORD", raising=False)

    async def must_not_run(canvas, account_id, term_id):
        """No Canvas work may happen without a password."""
        raise AssertionError("get_courses called before the password was checked")

    monkeypatch.setattr(orchestration.canvas_ops, "get_courses", must_not_run)
    job = Job(id="j-nopw", tool="download_course_content")

    with pytest.raises(ConfigError):
        await orchestration.run_download_course_content(
            job, term_id=118, canvas=_FakeCanvas(), account_id=1,
        )
    assert list(tool_env.iterdir()) == []


@pytest.mark.asyncio
async def test_course_listing_failure_removes_temp_folder(monkeypatch, tool_env):
    """Regression: if listing the term's courses fails, the job's temp folder is deleted."""

    async def failing_get_courses(canvas, account_id, term_id):
        """Canvas refuses the course listing."""
        raise CanvasApiError("403 on courses", status_code=403)

    monkeypatch.setattr(orchestration.canvas_ops, "get_courses", failing_get_courses)
    job = Job(id="j-listfail", tool="download_course_content")

    with pytest.raises(CanvasApiError):
        await orchestration.run_download_course_content(
            job, term_id=118, canvas=_FakeCanvas(), account_id=1,
        )
    assert list(tool_env.iterdir()) == []


@pytest.mark.asyncio
async def test_archive_write_failure_removes_downloaded_course_content(monkeypatch, tool_env):
    """Regression: if writing the archive fails, the downloaded .imscc files are not left on disk."""
    _patch_courses(monkeypatch, COURSES[:2])
    _patch_export(monkeypatch)

    def failing_write_archive(files, output_path, password):
        """Simulate a full disk while zipping."""
        raise OSError("No space left on device")

    monkeypatch.setattr(orchestration.service, "write_archive", failing_write_archive)
    job = Job(id="j-zipfail", tool="download_course_content")

    with pytest.raises(OSError):
        await orchestration.run_download_course_content(
            job, term_id=118, canvas=_FakeCanvas(), account_id=1,
        )
    assert list(tool_env.iterdir()) == []
    assert workspaces.get("j-zipfail") is None


@pytest.mark.asyncio
async def test_cancellation_mid_run_removes_downloaded_course_content(monkeypatch, tool_env):
    """Regression: cancelling while courses are still exporting deletes files already downloaded."""
    _patch_courses(monkeypatch, COURSES[:2])
    first_done = asyncio.Event()

    async def slow_export_one(canvas, course, tmp_dir, download_sem, poll_interval, timeout_seconds, on_status=None):
        """Course 1 downloads at once; course 2 hangs until cancelled."""
        if course.id == 1:
            dest = tmp_dir / "THE-101.imscc"
            dest.write_bytes(b"secret course content")
            first_done.set()
            return ExportResult(course=course, path=dest)
        await asyncio.Event().wait()

    monkeypatch.setattr(orchestration.service, "export_one", slow_export_one)
    job = Job(id="j-cancel", tool="download_course_content")

    task = asyncio.create_task(orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    ))
    await first_done.wait()
    assert any(tool_env.rglob("*.imscc"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert list(tool_env.iterdir()) == []
    assert workspaces.get("j-cancel") is None


@pytest.mark.asyncio
async def test_output_zip_env_sets_archive_filename(monkeypatch):
    """OUTPUT_ZIP renames the archive file inside the job folder."""
    monkeypatch.setenv("OUTPUT_ZIP", "fall_backups.zip")
    _patch_courses(monkeypatch, COURSES[:1])
    _patch_export(monkeypatch)
    job = Job(id="j-name", tool="download_course_content")

    result = await orchestration.run_download_course_content(
        job, term_id=118, canvas=_FakeCanvas(), account_id=1,
    )

    assert result["archive_filename"] == "fall_backups.zip"
    assert (workspaces.get("j-name") / "fall_backups.zip").is_file()


def test_workspace_cleanup_deletes_folder_and_is_idempotent(tmp_path):
    """workspaces.cleanup removes a registered folder and is harmless when repeated."""
    folder = tmp_path / "dcc_x"
    folder.mkdir()
    (folder / "a.zip").write_bytes(b"x")
    workspaces.register("j", folder)

    workspaces.cleanup("j")
    workspaces.cleanup("j")

    assert not folder.exists()
    assert workspaces.get("j") is None
