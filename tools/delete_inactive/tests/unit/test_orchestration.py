"""
Unit tests for delete_inactive.orchestration.run_delete_inactive.

Uses a mocked CanvasClient (httpx.MockTransport) and a real Job so
job.emit() calls exercise the real path. Most tests here check a
deletion safety guard: what is and isn't sent to Canvas as a DELETE.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from elearning_shared.jobs import Job
from tools.delete_inactive import orchestration
from tools.delete_inactive.exceptions import CutoffParseError, UnknownTermKeyError
from tools.delete_inactive.orchestration import run_delete_inactive

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105

ORG_COURSE = {"id": 1, "name": "Org Course", "sis_course_id": "202650-ORG-1-A"}


def _client_with_handler(handler) -> CanvasClient:
    """A shared CanvasClient whose HTTP calls are answered by ``handler``."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _job() -> Job:
    """A fresh real Job to collect emitted events."""
    return Job(id="test-job", tool="delete_inactive")


def _events(job: Job) -> list:
    """Drain every event the run emitted so far."""
    out = []
    while not job._queue.empty():
        event = job._queue.get_nowait()
        if event is not None:
            out.append(event)
    return out


def _enrollment(**overrides):
    """A raw inactive enrollment that passes every filter unless overridden."""
    base = {
        "id": 1, "user_id": 10, "course_id": 1, "sis_course_id": "X",
        "sis_section_id": "SEC1", "sis_user_id": "S1",
        "enrollment_state": "inactive", "type": "StudentEnrollment",
    }
    base.update(overrides)
    return base


def _routed_handler(*, courses, enrollments_by_course, delete_calls=None, fail_delete_ids=()):
    """Route by path/method: courses list, per-course enrollments, and DELETE tracking."""
    def handler(request):
        """Answer one request from the canned data."""
        path = request.url.path
        if request.method == "DELETE":
            if delete_calls is not None:
                delete_calls.append(path)
            enrollment_id = int(path.rsplit("/", 1)[1])
            if enrollment_id in fail_delete_ids:
                return httpx.Response(400, json={"errors": ["rejected"]})
            return httpx.Response(200, json={})
        if path.endswith("/courses"):
            return httpx.Response(200, json=courses)
        if "/enrollments" in path:
            course_id = int(path.split("/courses/")[1].split("/")[0])
            return httpx.Response(200, json=enrollments_by_course.get(course_id, []))
        return httpx.Response(404, json={"error": "unhandled"})
    return handler


async def _run(request_data, *, courses=(ORG_COURSE,), enrollments=None, delete_calls=None,
               fail_delete_ids=(), job=None, **kwargs):
    """Run the pipeline against canned Canvas data and return its result dict."""
    canvas = _client_with_handler(_routed_handler(
        courses=list(courses), enrollments_by_course=enrollments or {},
        delete_calls=delete_calls, fail_delete_ids=fail_delete_ids,
    ))
    return await run_delete_inactive(job or _job(), request_data, canvas=canvas, account_id=1, **kwargs)


class TestDryRun:
    async def test_dry_run_targets_but_does_not_delete(self):
        """A dry run counts and lists targets but sends no DELETE requests."""
        delete_calls = []
        enrollments = {1: [_enrollment(id=1), _enrollment(id=2, sis_user_id=None)]}

        result = await _run(
            {"term_key": "orgs", "dry_run": True}, enrollments=enrollments, delete_calls=delete_calls,
        )

        assert delete_calls == []
        assert result["stats"]["courses_scanned"] == 1
        assert result["stats"]["enrollments_found"] == 2
        assert result["stats"]["enrollments_targeted"] == 1
        assert result["stats"]["enrollments_skipped"] == 1
        assert result["stats"]["rollback_available"] is True
        assert result["rows"][0]["status"] == "targeted"

    async def test_missing_dry_run_flag_defaults_to_dry_run(self):
        """If dry_run is absent from the request, nothing is deleted."""
        delete_calls = []
        result = await _run(
            {"term_key": "orgs"}, enrollments={1: [_enrollment()]}, delete_calls=delete_calls,
        )
        assert delete_calls == []
        assert result["stats"]["dry_run"] is True
        assert result["stats"]["deletions_succeeded"] == 0

    async def test_dry_run_across_many_courses_sends_no_deletes(self):
        """No DELETE is sent for any course in a multi-course dry run."""
        delete_calls = []
        courses = [{"id": i, "name": f"C{i}", "sis_course_id": f"202650-ORG-{i}-A"} for i in range(1, 6)]
        enrollments = {i: [_enrollment(id=i * 10, sis_user_id=f"S{i}")] for i in range(1, 6)}
        result = await _run(
            {"term_key": "orgs", "dry_run": True}, courses=courses,
            enrollments=enrollments, delete_calls=delete_calls,
        )
        assert delete_calls == []
        assert result["stats"]["enrollments_targeted"] == 5
        assert {r["status"] for r in result["rows"]} == {"targeted"}

    async def test_dry_run_emits_completion_message(self):
        """A dry run ends with a progress message saying how many would be deleted."""
        job = _job()
        await _run({"term_key": "orgs", "dry_run": True}, enrollments={1: [_enrollment()]}, job=job)
        messages = [e.data.get("message", "") for e in _events(job)]
        assert any("Dry run complete" in m and "1 enrollment" in m for m in messages)
        assert any(m.startswith("[DRY RUN]") for m in messages)


class TestExecute:
    async def test_execute_deletes_targeted_enrollments(self):
        """A real run sends one DELETE per targeted enrollment and marks it deleted."""
        delete_calls = []
        result = await _run(
            {"term_key": "orgs", "dry_run": False},
            enrollments={1: [_enrollment(id=1)]}, delete_calls=delete_calls,
        )
        assert delete_calls == ["/api/v1/courses/1/enrollments/1"]
        assert result["stats"]["deletions_succeeded"] == 1
        assert result["stats"]["deletions_failed"] == 0
        assert result["rows"][0]["status"] == "deleted"

    async def test_execute_never_deletes_skipped_enrollments(self):
        """Enrollments lacking SIS IDs or not inactive are never sent a DELETE, even in a real run."""
        delete_calls = []
        enrollments = {1: [
            _enrollment(id=1),
            _enrollment(id=2, sis_user_id=None),
            _enrollment(id=3, sis_section_id=""),
            _enrollment(id=4, enrollment_state="active"),
        ]}
        result = await _run(
            {"term_key": "orgs", "dry_run": False}, enrollments=enrollments, delete_calls=delete_calls,
        )
        assert delete_calls == ["/api/v1/courses/1/enrollments/1"]
        assert result["stats"]["enrollments_skipped"] == 3
        assert [r["enrollment_id"] for r in result["rows"]] == [1]

    async def test_execute_with_cutoff_only_deletes_older_enrollments(self):
        """With a cutoff, a real run deletes only enrollments updated before it."""
        delete_calls = []
        enrollments = {1: [
            _enrollment(id=1, updated_at="2026-05-01T00:00:00Z"),
            _enrollment(id=2, sis_user_id="S2", updated_at="2026-06-01T00:00:00Z"),
            _enrollment(id=3, sis_user_id="S3", updated_at=None),
        ]}
        await _run(
            {"term_key": "orgs", "dry_run": False, "cutoff": "2026-05-12"},
            enrollments=enrollments, delete_calls=delete_calls,
        )
        assert delete_calls == ["/api/v1/courses/1/enrollments/1"]

    async def test_one_failed_deletion_does_not_abort_others(self):
        """A rejected DELETE marks that row failed (with detail) and the rest still run."""
        enrollments = {1: [_enrollment(id=1), _enrollment(id=2, user_id=11, sis_user_id="S2")]}
        result = await _run(
            {"term_key": "orgs", "dry_run": False}, enrollments=enrollments, fail_delete_ids={1},
        )
        assert result["stats"]["deletions_succeeded"] == 1
        assert result["stats"]["deletions_failed"] == 1
        rows = {r["enrollment_id"]: r for r in result["rows"]}
        assert rows[1]["status"] == "failed"
        assert rows[1]["detail"]
        assert rows[2]["status"] == "deleted"

    async def test_failed_deletions_emit_warning_and_keep_rollback(self):
        """Failures produce a warning event, and rollback stays available for every targeted row."""
        job = _job()
        result = await _run(
            {"term_key": "orgs", "dry_run": False},
            enrollments={1: [_enrollment(id=1)]}, fail_delete_ids={1}, job=job,
        )
        warnings = [e.data["message"] for e in _events(job) if e.type == "warning"]
        assert any("1 deletion(s) failed" in w for w in warnings)
        assert result["stats"]["rollback_available"] is True
        assert len(result["rows"]) == 1

    async def test_execute_emits_delete_progress(self):
        """Each deletion emits a 'delete' progress event, ending at 100%."""
        job = _job()
        enrollments = {1: [_enrollment(id=1), _enrollment(id=2, sis_user_id="S2")]}
        await _run({"term_key": "orgs", "dry_run": False}, enrollments=enrollments, job=job)
        delete_events = [e.data for e in _events(job) if e.data.get("phase") == "delete"]
        assert [d["completed"] for d in delete_events] == [1, 2]
        assert delete_events[-1]["total"] == 2
        assert delete_events[-1]["pct"] == 100


class TestScanPhase:
    async def test_scan_emits_one_progress_event_per_course(self):
        """Every scanned course emits a 'scan' progress event with running totals."""
        job = _job()
        courses = [{"id": i, "name": f"C{i}", "sis_course_id": f"202650-ORG-{i}-A"} for i in (1, 2, 3)]
        await _run({"term_key": "orgs", "dry_run": True}, courses=courses, job=job)
        scan = [e.data for e in _events(job) if e.data.get("phase") == "scan"]
        assert sorted(d["completed"] for d in scan) == [1, 2, 3]
        assert {d["total"] for d in scan} == {3}

    async def test_rows_carry_their_own_course(self):
        """Rows from different courses keep the right course id and name."""
        courses = [
            {"id": 1, "name": "Alpha", "sis_course_id": "202650-ORG-1-A"},
            {"id": 2, "name": "Beta", "sis_course_id": "202650-ORG-2-A"},
        ]
        enrollments = {1: [_enrollment(id=11)], 2: [_enrollment(id=22, sis_user_id="S2")]}
        result = await _run({"term_key": "orgs", "dry_run": True}, courses=courses, enrollments=enrollments)
        by_id = {r["enrollment_id"]: (r["course_id"], r["course_name"]) for r in result["rows"]}
        assert by_id == {11: (1, "Alpha"), 22: (2, "Beta")}

    async def test_enrollment_fetch_error_fails_run_before_any_delete(self):
        """If Canvas rejects an enrollment fetch, the run raises and no DELETE is ever sent."""
        delete_calls = []

        def handler(request):
            """Serve two courses; the second course's enrollment fetch is forbidden."""
            if request.method == "DELETE":
                delete_calls.append(request.url.path)
                return httpx.Response(200, json={})
            if request.url.path.endswith("/courses"):
                return httpx.Response(200, json=[
                    ORG_COURSE, {"id": 2, "name": "B", "sis_course_id": "202650-ORG-2-A"},
                ])
            if "/courses/2/" in request.url.path:
                return httpx.Response(403, json={"errors": ["forbidden"]})
            return httpx.Response(200, json=[_enrollment()])

        with pytest.raises(CanvasApiError):
            await run_delete_inactive(
                _job(), {"term_key": "orgs", "dry_run": False},
                canvas=_client_with_handler(handler), account_id=1,
            )
        assert delete_calls == []

    async def test_concurrency_limits_parallel_enrollment_fetches(self):
        """No more enrollment fetches are in flight at once than the concurrency setting."""
        in_flight = 0
        peak = 0

        async def handler(request):
            """Track how many enrollment fetches overlap."""
            nonlocal in_flight, peak
            if request.url.path.endswith("/courses"):
                return httpx.Response(200, json=[
                    {"id": i, "name": f"C{i}", "sis_course_id": f"X{i}"} for i in range(1, 9)
                ])
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.01)
            in_flight -= 1
            return httpx.Response(200, json=[])

        await run_delete_inactive(
            _job(), {"term_key": "orgs", "dry_run": True},
            canvas=_client_with_handler(handler), account_id=1, concurrency=2,
        )
        assert 1 <= peak <= 2


class TestNoTargets:
    async def test_no_courses_returns_empty_rows(self):
        """A term with no courses finishes early with a warning and no rows."""
        job = _job()
        result = await _run({"term_key": "orgs", "dry_run": False}, courses=[], job=job)
        assert result["rows"] == []
        assert result["stats"]["courses_scanned"] == 0
        assert result["stats"]["rollback_available"] is False
        assert any("No courses found" in e.data.get("message", "") for e in _events(job))

    async def test_no_targetable_enrollments_returns_empty_rows(self):
        """When every enrollment is skipped, nothing is targeted and no rollback is offered."""
        delete_calls = []
        result = await _run(
            {"term_key": "orgs", "dry_run": False},
            enrollments={1: [_enrollment(sis_user_id=None)]}, delete_calls=delete_calls,
        )
        assert result["rows"] == []
        assert result["stats"]["enrollments_skipped"] == 1
        assert result["stats"]["rollback_available"] is False
        assert delete_calls == []


class TestResultShape:
    async def test_stats_include_every_summary_field(self):
        """The stats dict carries every field the frontend and downloads read."""
        result = await _run({"term_key": "orgs", "dry_run": True}, enrollments={1: [_enrollment()]})
        assert set(result) == {"rows", "stats", "metrics"}
        assert set(result["stats"]) == {
            "term_key", "term_label", "dry_run", "cutoff", "courses_scanned",
            "enrollments_found", "enrollments_targeted", "enrollments_skipped",
            "deletions_succeeded", "deletions_failed", "rollback_available",
            "config_stale_warning",
        }
        assert result["stats"]["term_key"] == "orgs"
        assert result["stats"]["term_label"].startswith("Student Organizations")


class TestConfigStaleness:
    async def test_stale_config_emits_warning(self, monkeypatch):
        """If term_config hasn't been reviewed in over a year, the run warns and records it."""
        monkeypatch.setattr(orchestration, "LAST_REVIEWED", date(2000, 1, 1))
        job = _job()
        result = await _run({"term_key": "orgs", "dry_run": True}, courses=[], job=job)
        assert "last reviewed" in result["stats"]["config_stale_warning"]
        assert any(
            e.type == "warning" and "last reviewed" in e.data["message"] for e in _events(job)
        )

    async def test_fresh_config_has_no_warning(self, monkeypatch):
        """A recently reviewed term_config produces no staleness warning."""
        monkeypatch.setattr(orchestration, "LAST_REVIEWED", date.today())
        result = await _run({"term_key": "orgs", "dry_run": True}, courses=[])
        assert result["stats"]["config_stale_warning"] is None


class TestCutoff:
    async def test_cutoff_excludes_recently_updated_enrollments(self):
        """A dry run with a cutoff targets only enrollments updated before it."""
        enrollments = {1: [
            _enrollment(id=1, updated_at="2026-05-01T00:00:00Z"),
            _enrollment(id=2, user_id=11, sis_user_id="S2", updated_at="2026-06-01T00:00:00Z"),
        ]}
        result = await _run(
            {"term_key": "orgs", "dry_run": True, "cutoff": "2026-05-12"}, enrollments=enrollments,
        )
        assert result["stats"]["enrollments_targeted"] == 1
        assert result["stats"]["enrollments_skipped"] == 1
        assert result["stats"]["cutoff"] == "2026-05-12T04:00:00+00:00"
        assert [r["enrollment_id"] for r in result["rows"]] == [1]

    async def test_no_cutoff_behaves_as_before(self):
        """Without a cutoff, a missing updated_at doesn't block targeting."""
        result = await _run(
            {"term_key": "orgs", "dry_run": True}, enrollments={1: [_enrollment(id=1, updated_at=None)]},
        )
        assert result["stats"]["enrollments_targeted"] == 1
        assert result["stats"]["cutoff"] is None

    async def test_empty_cutoff_string_is_treated_as_no_cutoff(self):
        """An empty cutoff string means an ordinary run."""
        result = await _run(
            {"term_key": "orgs", "dry_run": True, "cutoff": ""},
            enrollments={1: [_enrollment(updated_at=None)]},
        )
        assert result["stats"]["cutoff"] is None
        assert result["stats"]["enrollments_targeted"] == 1

    async def test_invalid_cutoff_propagates_before_any_canvas_call(self):
        """A bad cutoff raises before Canvas is contacted."""
        calls = []
        canvas = _client_with_handler(lambda r: calls.append(r) or httpx.Response(200, json=[]))
        with pytest.raises(CutoffParseError):
            await run_delete_inactive(
                _job(), {"term_key": "orgs", "dry_run": False, "cutoff": "garbage"},
                canvas=canvas, account_id=1,
            )
        assert calls == []


class TestUnknownTerm:
    async def test_unknown_term_key_propagates(self):
        """An unknown term key raises before Canvas is contacted."""
        calls = []
        canvas = _client_with_handler(lambda r: calls.append(r) or httpx.Response(200, json=[]))
        with pytest.raises(UnknownTermKeyError):
            await run_delete_inactive(
                _job(), {"term_key": "not-real", "dry_run": False}, canvas=canvas, account_id=1,
            )
        assert calls == []
