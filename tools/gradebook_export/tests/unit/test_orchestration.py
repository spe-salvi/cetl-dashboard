"""Unit tests for gradebook_export's orchestration layer."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from elearning_shared.jobs import Job

from tools.gradebook_export import orchestration
from tools.gradebook_export.models import Course


def _skip_login(monkeypatch):
    """Stand in for the automatic Canvas login (covered in test_orchestration_auth.py)."""
    async def fake_resolve_client(job, *, base_url, api_token):
        """Return a dummy client instead of logging in."""
        return object()
    monkeypatch.setattr(orchestration, "_resolve_client", fake_resolve_client)


@pytest.mark.asyncio
async def test_missing_login_credentials_raises_value_error(monkeypatch):
    """Without backdoor login credentials the run fails up front with a ValueError."""
    for name in ("CANVAS_BACKDOOR_URL", "CANVAS_ADMIN_USERNAME", "CANVAS_ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    job = Job(id="test-job", tool="gradebook_export")

    with pytest.raises(ValueError, match="log in to Canvas"):
        await orchestration.run_gradebook_export(
            job, {}, account_id=1, base_url="https://canvas.test", api_token="tok", archive_password="pw",
        )


@pytest.mark.asyncio
async def test_no_courses_found_writes_no_archive(monkeypatch):
    """An empty term returns zero totals and no archive or temp dir."""
    _skip_login(monkeypatch)

    async def fake_to_thread(fn, *args):
        """Stand in for the pipeline: no courses found."""
        return [], [], []

    monkeypatch.setattr(orchestration.asyncio, "to_thread", fake_to_thread)

    job = Job(id="test-job", tool="gradebook_export")
    result = await orchestration.run_gradebook_export(
        job, {},
        account_id=1, base_url="https://canvas.test", api_token="tok", archive_password="pw",
    )

    assert result["total_courses"] == 0
    assert result["archive_path"] is None
    assert result["job_dir"] is None


@pytest.mark.asyncio
async def test_zero_successes_writes_no_archive(monkeypatch):
    """When every course fails, no archive is written and the temp dir is removed."""
    _skip_login(monkeypatch)

    courses = [
        Course(id=1, name="A", course_code="A", account_id=1),
        Course(id=2, name="B", course_code="B", account_id=1),
    ]
    results = [
        {"course": courses[0], "succeeded": False, "error": "boom"},
        {"course": courses[1], "succeeded": False, "error": "boom"},
    ]

    async def fake_to_thread(fn, *args):
        """Stand in for the pipeline: two courses, both failed."""
        return courses, [], results   # no exports produced

    monkeypatch.setattr(orchestration.asyncio, "to_thread", fake_to_thread)

    write_archive_calls = []

    def spy_write_archive(exports, output_path, password):
        """Fail the test if the orchestrator tries to write an archive."""
        write_archive_calls.append(exports)
        raise AssertionError("write_archive should not be called when nothing succeeded")

    monkeypatch.setattr(orchestration, "write_archive", spy_write_archive)

    job = Job(id="test-job-2", tool="gradebook_export")
    result = await orchestration.run_gradebook_export(
        job, {},
        account_id=1, base_url="https://canvas.test", api_token="tok", archive_password="pw",
    )

    assert write_archive_calls == []
    assert result["succeeded"] == 0
    assert result["failed"] == 2
    assert result["archive_path"] is None
    assert result["job_dir"] is None
    assert len(result["courses"]) == 2


@pytest.mark.asyncio
async def test_success_path_writes_archive_and_course_rows(monkeypatch, tmp_path, request):
    """A successful course produces an archive path, a job dir and a flattened course row."""
    _skip_login(monkeypatch)

    course = Course(id=1, name="A", course_code="A", account_id=1)
    from tools.gradebook_export.models import GradebookExport, GradebookJobResponse
    export = GradebookExport(
        course=course,
        job=GradebookJobResponse(attachment_id=1, progress_id=1, filename="x.csv"),
        csv_bytes=b"a,b\n1,2\n",
    )
    results = [{"course": course, "succeeded": True, "error": None}]

    async def fake_to_thread(fn, *args):
        """Stand in for the pipeline: one course, exported."""
        return [course], [export], results

    monkeypatch.setattr(orchestration.asyncio, "to_thread", fake_to_thread)

    written_paths = []

    def fake_write_archive(exports, output_path, password):
        """Write placeholder bytes where the archive would go."""
        output_path.write_bytes(b"fake zip bytes")
        written_paths.append(output_path)
        return output_path

    monkeypatch.setattr(orchestration, "write_archive", fake_write_archive)

    job = Job(id="test-job-3", tool="gradebook_export")
    result = await orchestration.run_gradebook_export(
        job, {},
        account_id=1, base_url="https://canvas.test", api_token="tok", archive_password="pw",
    )

    assert result["succeeded"] == 1
    assert result["failed"] == 0
    assert result["archive_path"] is not None
    assert result["job_dir"] is not None
    assert result["courses"] == [
        {"course_id": 1, "course_code": "A", "course_name": "A", "succeeded": True, "error": None}
    ]

    # cleanup the temp dir this test created
    import shutil
    shutil.rmtree(result["job_dir"], ignore_errors=True)


# ── canary: fail once with Canvas's reason, not once per course ─────────────

from tools.gradebook_export.exceptions import GradebookCanvasError


class _Svc:
    def __init__(self, outcomes):
        """Queue up the outcomes (return values or exceptions) for successive trigger calls."""
        self.outcomes, self.calls = list(outcomes), 0

    def trigger(self, course):
        """Return or raise the next queued outcome, counting calls."""
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _courses(n):
    """Build n simple Course objects named C1..Cn."""
    return [Course(id=i, name=f"C{i}", course_code=f"C{i}", account_id=1) for i in range(1, n + 1)]


def test_canary_stops_the_run_when_every_probe_is_an_auth_refusal():
    """Three auth refusals in a row stop the run with one clear error instead of failing every course."""
    svc = _Svc([GradebookCanvasError(403, "MFA required [POST https://c/courses/1/gradebook_csv]")] * 3)
    with pytest.raises(RuntimeError, match="stopped instead of failing all 10"):
        orchestration._canary_check(svc, _courses(10))
    assert svc.calls == 3


def test_canary_passes_as_soon_as_one_probe_works():
    """The canary stops probing as soon as one course's export starts successfully."""
    svc = _Svc([GradebookCanvasError(403, "no access to this course"), object()])
    orchestration._canary_check(svc, _courses(10))
    assert svc.calls == 2


def test_canary_ignores_non_auth_errors():
    """A non-auth error (e.g. 500) on the first probe is a course problem, so the run carries on."""
    svc = _Svc([GradebookCanvasError(500, "boom")])
    orchestration._canary_check(svc, _courses(10))      # a course-level problem: carry on
    assert svc.calls == 1


def test_canary_ignores_unexpected_exceptions():
    """A non-Canvas exception during the probe never blocks the run."""
    svc = _Svc([KeyError("progress_id")])
    orchestration._canary_check(svc, _courses(5))
    assert svc.calls == 1


def test_canary_with_a_single_course_probes_only_that_course():
    """With fewer than three courses, only those are probed and the message counts them correctly."""
    svc = _Svc([GradebookCanvasError(422, "bad CSRF")])
    with pytest.raises(RuntimeError, match=r"all 1 test course\(s\).*C1: Canvas error 422: bad CSRF"):
        orchestration._canary_check(svc, _courses(1))
    assert svc.calls == 1


# ── run_gradebook_export: settings fallbacks, events, archive ───────────────

def _drain(job):
    """Pull every event the job has emitted so far, as (type, data) pairs."""
    events = []
    while not job._queue.empty():
        ev = job._queue.get_nowait()
        if ev is not None:
            events.append((ev.type, ev.data))
    return events


def _capture_pipeline_args(monkeypatch, outcome=([], [], [])):
    """Replace asyncio.to_thread with a fake that records the pipeline's positional args and returns *outcome*."""
    seen = {}

    async def fake_to_thread(fn, *args):
        """Record the args the orchestrator passes to _run_pipeline."""
        seen["args"] = args
        return outcome

    monkeypatch.setattr(orchestration.asyncio, "to_thread", fake_to_thread)
    return seen


async def _run(request_data=None, password="pw"):
    """Run the orchestrator once with dummy credentials; return (job, result)."""
    job = Job(id="j", tool="gradebook_export")
    result = await orchestration.run_gradebook_export(
        job, request_data or {},
        account_id=1, base_url="https://canvas.test", api_token="tok", archive_password=password,
    )
    return job, result


@pytest.mark.asyncio
async def test_blank_term_and_stop_on_error_fall_back_to_env(monkeypatch):
    """With no term_id/stop_on_error in the request, ENROLLMENT_TERM_ID and STOP_ON_ERROR are used."""
    _skip_login(monkeypatch)
    monkeypatch.setenv("ENROLLMENT_TERM_ID", "117")
    monkeypatch.setenv("STOP_ON_ERROR", "true")
    seen = _capture_pipeline_args(monkeypatch)

    _, result = await _run({"term_id": None, "stop_on_error": None})

    _client, account_id, term_id, stop_on_error = seen["args"][:4]
    assert (account_id, term_id, stop_on_error) == (1, 117, True)
    assert result["term_id"] == 117


@pytest.mark.asyncio
async def test_request_values_override_env(monkeypatch):
    """A term_id and stop_on_error=False in the request beat the .env defaults."""
    _skip_login(monkeypatch)
    monkeypatch.setenv("ENROLLMENT_TERM_ID", "117")
    monkeypatch.setenv("STOP_ON_ERROR", "true")
    seen = _capture_pipeline_args(monkeypatch)

    await _run({"term_id": 200, "stop_on_error": False})

    assert seen["args"][2:4] == (200, False)


@pytest.mark.asyncio
async def test_no_term_anywhere_means_all_terms(monkeypatch):
    """No term in the request or .env runs across all terms and says so in the start event."""
    _skip_login(monkeypatch)
    monkeypatch.delenv("ENROLLMENT_TERM_ID", raising=False)
    seen = _capture_pipeline_args(monkeypatch)

    job, _ = await _run()

    assert seen["args"][2] is None
    assert ("start", {"message": "Fetching courses for term all terms..."}) in _drain(job)


@pytest.mark.asyncio
async def test_no_courses_emits_a_warning(monkeypatch):
    """An empty term finishes with a 'nothing to export' warning."""
    _skip_login(monkeypatch)
    _capture_pipeline_args(monkeypatch)
    job, _ = await _run()
    assert ("warning", {"message": "No courses found — nothing to export."}) in _drain(job)


def _one_success_one_failure():
    """Pipeline output for two courses where A exported and B failed."""
    from tools.gradebook_export.models import GradebookExport, GradebookJobResponse

    a, b = _courses(2)
    export = GradebookExport(
        course=a, job=GradebookJobResponse(attachment_id=1, progress_id=1, filename="x.csv"),
        csv_bytes=b"name,grade\nAnn,A\n",
    )
    results = [
        {"course": a, "succeeded": True, "error": None},
        {"course": b, "succeeded": False, "error": "Canvas error 500: boom"},
    ]
    return [a, b], [export], results


@pytest.mark.asyncio
async def test_partial_failure_writes_real_encrypted_archive_and_warns(monkeypatch, tmp_path):
    """Successes are packed into a real archive under the app temp dir; failures are counted and warned about."""
    import pyzipper

    _skip_login(monkeypatch)
    monkeypatch.setattr(orchestration.paths, "temp_dir", lambda: tmp_path)
    _capture_pipeline_args(monkeypatch, _one_success_one_failure())

    job, result = await _run(password="s3cret")

    assert (result["total_courses"], result["succeeded"], result["failed"]) == (2, 1, 1)
    assert result["courses"][1] == {
        "course_id": 2, "course_code": "C2", "course_name": "C2",
        "succeeded": False, "error": "Canvas error 500: boom",
    }
    archive = Path(result["archive_path"])
    assert archive.name == "gradebooks.zip"
    assert archive.parent == Path(result["job_dir"]).resolve()
    assert Path(result["job_dir"]).parent == tmp_path
    with pyzipper.AESZipFile(archive) as zf:
        zf.setpassword(b"s3cret")
        assert zf.read("gradebooks/C1_1_gradebook.csv") == b"name,grade\nAnn,A\n"

    events = _drain(job)
    assert ("warning", {"message": "1 course(s) failed to export — see the results for detail."}) in events
    assert all("s3cret" not in str(data) for _, data in events)


@pytest.mark.asyncio
async def test_output_zip_env_renames_the_archive(monkeypatch, tmp_path):
    """OUTPUT_ZIP changes the archive's filename inside the job dir."""
    _skip_login(monkeypatch)
    monkeypatch.setenv("OUTPUT_ZIP", "fall_grades.zip")
    monkeypatch.setattr(orchestration.paths, "temp_dir", lambda: tmp_path)
    _capture_pipeline_args(monkeypatch, _one_success_one_failure())

    _, result = await _run()

    assert Path(result["archive_path"]).name == "fall_grades.zip"


@pytest.mark.asyncio
async def test_archive_write_failure_removes_the_temp_dir(monkeypatch, tmp_path):
    """Regression: if packing the archive raises, the job's temp dir is deleted rather than leaked."""
    _skip_login(monkeypatch)
    monkeypatch.setattr(orchestration.paths, "temp_dir", lambda: tmp_path)
    _capture_pipeline_args(monkeypatch, _one_success_one_failure())

    def disk_full(exports, output_path, password):
        """Simulate the disk filling up mid-write."""
        output_path.write_bytes(b"partial")
        raise OSError("No space left on device")

    monkeypatch.setattr(orchestration, "write_archive", disk_full)

    with pytest.raises(OSError, match="No space left"):
        await _run()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_progress_from_the_worker_thread_reaches_the_job_stream(monkeypatch):
    """Per-course progress called on the pipeline's worker thread arrives as 'progress' events on the job."""
    _skip_login(monkeypatch)

    def fake_pipeline(client, account_id, term_id, stop_on_error, max_workers,
                      poll_initial_wait, poll_interval, poll_max_wait, on_progress):
        """Report one course's progress from the worker thread, then find nothing to archive."""
        on_progress("C1: exported (1/1)")
        return [], [], []

    monkeypatch.setattr(orchestration, "_run_pipeline", fake_pipeline)

    job, _ = await _run()
    await asyncio.sleep(0)    # let the call_soon_threadsafe callback run

    assert ("progress", {"message": "C1: exported (1/1)"}) in _drain(job)


@pytest.mark.asyncio
async def test_pipeline_failure_propagates(monkeypatch):
    """An error escaping the pipeline (e.g. stop_on_error, or the canary) fails the whole run."""
    _skip_login(monkeypatch)

    async def fake_to_thread(fn, *args):
        """Fail the way the canary does when the session is refused."""
        raise RuntimeError("Canvas refused the gradebook export request")

    monkeypatch.setattr(orchestration.asyncio, "to_thread", fake_to_thread)
    with pytest.raises(RuntimeError, match="refused"):
        await _run()


# ── _run_pipeline (the blocking body) ────────────────────────────────────────

def _pipeline_client(raw_courses):
    """A fake CanvasClient listing *raw_courses* whose exports all complete immediately."""
    client = MagicMock()
    client.paginate.return_value = iter(raw_courses)
    client.post_web.return_value = {"attachment_id": "1", "progress_id": "2", "filename": "g.csv"}
    client.get.return_value = {"id": 2, "workflow_state": "completed", "completion": 100}
    client.download_web.return_value = b"csv"
    return client


def test_run_pipeline_with_no_courses_never_triggers_an_export():
    """No courses means no canary and no export request to Canvas."""
    client = _pipeline_client([])
    courses, exports, results = orchestration._run_pipeline(
        client, 1, 118, False, 2, 0, 0, 0, lambda m: None,
    )
    assert (courses, exports, results) == ([], [], [])
    client.post_web.assert_not_called()


def test_run_pipeline_exports_every_listed_course():
    """Listed courses are canary-checked then exported; each gets a result row and progress line."""
    client = _pipeline_client([
        {"id": 1, "name": "A", "course_code": "A1"},
        {"id": 2, "name": "B", "course_code": "B1"},
    ])
    messages = []
    with patch("time.sleep"):
        courses, exports, results = orchestration._run_pipeline(
            client, 9, 118, False, 2, 0, 1, 10, messages.append,
        )

    assert [c.id for c in courses] == [1, 2]
    assert sorted(e.course.id for e in exports) == [1, 2]
    assert all(r["succeeded"] for r in results)
    assert len(messages) == 2
    assert client.paginate.call_args.args == ("accounts/9/courses",)
    # The canary's probe is a real trigger, so the first course is triggered twice.
    assert client.post_web.call_count == 3


def test_run_pipeline_stops_before_exporting_when_the_session_is_refused():
    """If the canary sees only auth refusals, the run stops with Canvas's reason and exports nothing."""
    client = _pipeline_client([{"id": i, "name": f"C{i}", "course_code": f"C{i}"} for i in range(1, 6)])
    client.post_web.side_effect = GradebookCanvasError(403, "Multi-factor authentication is required")
    with pytest.raises(RuntimeError, match="stopped instead of failing all 5"):
        orchestration._run_pipeline(client, 1, None, False, 2, 0, 0, 0, lambda m: None)
    assert client.post_web.call_count == 3
    client.download_web.assert_not_called()
