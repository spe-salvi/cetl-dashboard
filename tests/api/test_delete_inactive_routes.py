"""Tests for the delete_inactive router — endpoint contracts, validation guards, and the two downloads."""

from __future__ import annotations

import asyncio
import csv
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from elearning_shared.jobs import JobRegistry, JobStatus
from tests.api.conftest import wait_for_job

API = "/api/delete_inactive"


@pytest.fixture
def registry():
    """A fresh job registry per test."""
    return JobRegistry()


def _stub_row(status="targeted", **overrides):
    """One audit row, shaped like TargetedEnrollment.to_row()."""
    row = {
        "course_id": 1, "sis_course_id": "202650-ORG-1-A", "course_name": "Org Course",
        "enrollment_id": 1, "user_id": 10, "sis_user_id": "S1", "sis_section_id": "SEC1",
        "role": "student", "status": status, "detail": "", "timestamp": "2026-01-01T00:00:00Z",
    }
    row.update(overrides)
    return row


def _stats(**overrides):
    """A stats dict shaped like orchestration._finish()'s."""
    stats = {
        "term_key": "orgs", "term_label": "Student Organizations", "dry_run": True,
        "cutoff": None, "courses_scanned": 0, "enrollments_found": 0, "enrollments_targeted": 0,
        "enrollments_skipped": 0, "deletions_succeeded": 0, "deletions_failed": 0,
        "rollback_available": False, "config_stale_warning": None,
    }
    stats.update(overrides)
    return stats


@pytest.fixture
def account_id(monkeypatch):
    """Provide the CANVAS_ACCOUNT_ID the route reads when starting a job."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")


@pytest.fixture
def captured():
    """Collects the arguments each stubbed orchestration call received."""
    return []


@pytest.fixture
def stub_work(monkeypatch, captured, account_id):
    """Replace the real pipeline with a stub returning one row, recording its inputs."""
    async def _stub(job, request_data, *, canvas, account_id, concurrency=10):
        """Emit a start event and return one targeted (or deleted) row."""
        captured.append({"request_data": request_data, "account_id": account_id, "concurrency": concurrency})
        job.emit("start", message="Resolving courses...")
        await asyncio.sleep(0)
        dry_run = request_data.get("dry_run", True)
        return {
            "rows": [_stub_row("targeted" if dry_run else "deleted")],
            "stats": _stats(
                term_key=request_data.get("term_key"), dry_run=dry_run, courses_scanned=1,
                enrollments_found=1, enrollments_targeted=1,
                deletions_succeeded=0 if dry_run else 1, rollback_available=True,
            ),
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", _stub)
    return _stub


def _use_result(monkeypatch, rows, stats):
    """Stub the pipeline to return exactly these rows and stats."""
    async def _stub(job, request_data, *, canvas, account_id, concurrency=10):
        """Return the canned result."""
        return {"rows": rows, "stats": stats, "metrics": {}}

    monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", _stub)


@pytest.fixture
def client(registry):
    """A TestClient (lifespan running) wired to the test registry and a dummy Canvas client."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, registry, body=None) -> str:
    """POST a run, wait for it to finish, and return its job id."""
    response = client.post(API, json=body or {"term_key": "orgs"})
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestListTerms:
    def test_returns_configured_terms_no_canvas_call(self, client):
        """GET /terms lists all 13 configured keys."""
        response = client.get(f"{API}/terms")
        assert response.status_code == 200
        keys = {t["key"] for t in response.json()}
        assert "orgs" in keys
        assert "fall-main" in keys
        assert len(response.json()) == 13

    def test_entries_carry_label_and_include_orgs(self, client):
        """Each term entry has a label and whether it also sweeps org courses."""
        terms = {t["key"]: t for t in client.get(f"{API}/terms").json()}
        assert terms["fall-main"]["include_orgs"] is True
        assert terms["fall-gaming"]["include_orgs"] is False
        assert terms["orgs"]["label"].startswith("Student Organizations")


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A known term key starts a job (202)."""
        response = client.post(API, json={"term_key": "orgs"})
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_missing_term_key_returns_422(self, client, stub_work):
        """term_key is required."""
        assert client.post(API, json={}).status_code == 422

    def test_unknown_term_key_returns_422_without_starting_job(self, client, stub_work, registry, captured):
        """An unknown term key is rejected up front and no job is created."""
        response = client.post(API, json={"term_key": "not-a-term"})
        assert response.status_code == 422
        assert "Unknown term key" in response.json()["detail"]
        assert registry.list_jobs() == []
        assert captured == []

    def test_invalid_cutoff_returns_422_without_starting_job(self, client, stub_work, registry):
        """An unparseable cutoff is rejected up front with a format hint, before any job runs."""
        response = client.post(API, json={"term_key": "orgs", "cutoff": "next tuesday"})
        assert response.status_code == 422
        assert "ISO 8601" in response.json()["detail"]
        assert registry.list_jobs() == []

    def test_valid_cutoff_is_passed_through(self, client, stub_work, registry, captured):
        """A valid cutoff is accepted and handed to the pipeline as typed."""
        _start(client, registry, {"term_key": "orgs", "cutoff": "2026-05-12T17:00:00-04:00"})
        assert captured[0]["request_data"]["cutoff"] == "2026-05-12T17:00:00-04:00"

    def test_dry_run_defaults_true(self, client, stub_work, registry, captured):
        """Omitting dry_run means a dry run — the pipeline receives dry_run=True."""
        job_id = _start(client, registry)
        assert captured[0]["request_data"]["dry_run"] is True
        result = client.get(f"{API}/{job_id}").json()["result"]
        assert result["stats"]["dry_run"] is True

    def test_explicit_dry_run_false_reaches_pipeline(self, client, stub_work, registry, captured):
        """dry_run=false is passed through so a real deletion can run."""
        _start(client, registry, {"term_key": "orgs", "dry_run": False})
        assert captured[0]["request_data"]["dry_run"] is False

    def test_non_boolean_dry_run_returns_422(self, client, stub_work):
        """A dry_run value that isn't boolean-like is rejected rather than guessed at."""
        response = client.post(API, json={"term_key": "orgs", "dry_run": "maybe"})
        assert response.status_code == 422

    def test_concurrency_and_account_id_passed_to_pipeline(self, client, stub_work, registry, captured):
        """The requested concurrency and the configured account id reach the pipeline."""
        _start(client, registry, {"term_key": "orgs", "concurrency": 7})
        assert captured[0]["concurrency"] == 7
        assert captured[0]["account_id"] == 1

    @pytest.mark.parametrize("value", [0, 51, 999])
    def test_concurrency_out_of_range_returns_422(self, client, stub_work, value):
        """Concurrency outside 1–50 is rejected."""
        response = client.post(API, json={"term_key": "orgs", "concurrency": value})
        assert response.status_code == 422


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is 404."""
        assert client.get(f"{API}/no-such-id").status_code == 404

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot replaces the row list with row_count."""
        job_id = _start(client, registry)
        result = client.get(f"{API}/{job_id}").json()["result"]
        assert "rows" not in result
        assert result["row_count"] == 1
        assert result["stats"]["term_label"] == "Student Organizations"

    def test_failed_job_reports_error(self, client, registry, monkeypatch, account_id):
        """A pipeline exception shows up as a failed job with its message."""
        async def boom(job, request_data, *, canvas, account_id, concurrency=10):
            """Fail the way a Canvas outage would."""
            raise RuntimeError("Canvas exploded")

        monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", boom)
        job_id = _start(client, registry)
        snap = client.get(f"{API}/{job_id}").json()
        assert snap["status"] == "failed"
        assert snap["error"] == "Canvas exploded"


class TestGetRows:
    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job returns its full row list."""
        job_id = _start(client, registry)
        response = client.get(f"{API}/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["enrollment_id"] == 1

    def test_unknown_returns_404(self, client):
        """Rows for an unknown job id are 404."""
        assert client.get(f"{API}/no-such-id/rows").status_code == 404

    def test_incomplete_returns_409(self, client, registry, monkeypatch, account_id):
        """Rows for a still-running job are 409."""
        async def hang(job, request_data, *, canvas, account_id, concurrency=10):
            """Never finish within the test."""
            await asyncio.sleep(10)
            return {"rows": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", hang)
        job_id = client.post(API, json={"term_key": "orgs"}).json()["job_id"]
        try:
            assert client.get(f"{API}/{job_id}/rows").status_code == 409
        finally:
            # Cancel via the route so it runs on the app's event loop thread.
            client.delete(f"{API}/{job_id}")
            wait_for_job(registry, job_id)


class TestCancel:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is 404."""
        assert client.delete(f"{API}/no-such-id").status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start(client, registry)
        assert client.delete(f"{API}/{job_id}").status_code == 409

    def test_running_job_is_cancelled(self, client, registry, monkeypatch, account_id):
        """Cancelling a running job returns 200 and the job ends CANCELLED, with no downloads."""
        async def hang(job, request_data, *, canvas, account_id, concurrency=10):
            """Never finish on its own."""
            await asyncio.sleep(10)

        monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", hang)
        job_id = client.post(API, json={"term_key": "orgs"}).json()["job_id"]
        response = client.delete(f"{API}/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED
        assert client.get(f"{API}/{job_id}/rollback").status_code == 409


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream delivers the start event and ends with the result event."""
        job_id = client.post(API, json={"term_key": "orgs"}).json()["job_id"]

        with client.stream("GET", f"{API}/{job_id}/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            events = []
            for line in r.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                events.append(json.loads(line[len("data:"):].strip()))
                if events[-1]["type"] == "result":
                    break

        types = [e["type"] for e in events]
        assert "start" in types
        assert types[-1] == "result"

    def test_unknown_returns_404(self, client):
        """Streaming an unknown job is 404."""
        assert client.get(f"{API}/no-such-id/stream").status_code == 404


class TestRollbackDownload:
    def test_completed_returns_csv(self, client, stub_work, registry):
        """A finished run's rollback CSV has the SIS-import header and a row per target."""
        job_id = _start(client, registry)
        response = client.get(f"{API}/{job_id}/rollback")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        body = response.content.decode("utf-8-sig")
        assert body.splitlines()[0] == '"user_id","role","section_id","status"'
        assert '"S1"' in body
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd and ".csv" in cd

    def test_csv_starts_with_utf8_bom(self, client, stub_work, registry):
        """The CSV is written with a UTF-8 BOM, as Canvas SIS import expects."""
        job_id = _start(client, registry)
        assert client.get(f"{API}/{job_id}/rollback").content.startswith(b"\xef\xbb\xbf")

    def test_csv_rows_restore_each_enrollment_as_inactive(self, client, registry, monkeypatch, account_id):
        """Each CSV row maps a targeted enrollment back to user/role/section with status inactive."""
        rows = [
            _stub_row("deleted", enrollment_id=1, sis_user_id="S1", role="student", sis_section_id="SEC1"),
            _stub_row("failed", enrollment_id=2, sis_user_id="Ñoño, Jr.", role="teacher", sis_section_id="SEC 2"),
        ]
        _use_result(monkeypatch, rows, _stats(dry_run=False, rollback_available=True))
        job_id = _start(client, registry)
        body = client.get(f"{API}/{job_id}/rollback").content.decode("utf-8-sig")
        parsed = list(csv.DictReader(io.StringIO(body)))
        assert parsed == [
            {"user_id": "S1", "role": "student", "section_id": "SEC1", "status": "inactive"},
            {"user_id": "Ñoño, Jr.", "role": "teacher", "section_id": "SEC 2", "status": "inactive"},
        ]

    def test_real_run_filename_is_tagged_run(self, client, stub_work, registry):
        """A real run's rollback filename names the term and is tagged 'run', not DRYRUN."""
        job_id = _start(client, registry, {"term_key": "orgs", "dry_run": False})
        cd = client.get(f"{API}/{job_id}/rollback").headers["content-disposition"]
        assert f"rollback_orgs_run_{job_id[:8]}.csv" in cd

    def test_dry_run_rollback_is_also_downloadable(self, client, stub_work, registry):
        """A dry run's rollback CSV can be downloaded as a preview, tagged DRYRUN."""
        job_id = _start(client, registry, {"term_key": "orgs", "dry_run": True})
        response = client.get(f"{API}/{job_id}/rollback")
        assert response.status_code == 200
        assert "DRYRUN" in response.headers.get("content-disposition", "")

    def test_no_rows_returns_409(self, client, registry, monkeypatch, account_id):
        """With nothing targeted there is nothing to roll back (409)."""
        _use_result(monkeypatch, [], _stats())
        job_id = _start(client, registry)
        assert client.get(f"{API}/{job_id}/rollback").status_code == 409

    def test_unknown_returns_404(self, client):
        """Rollback for an unknown job is 404."""
        assert client.get(f"{API}/no-such-id/rollback").status_code == 404

    def test_failed_job_returns_409(self, client, registry, monkeypatch, account_id):
        """A failed job offers no rollback CSV."""
        async def boom(job, request_data, *, canvas, account_id, concurrency=10):
            """Fail immediately."""
            raise RuntimeError("nope")

        monkeypatch.setattr("tools.delete_inactive.routes.run_delete_inactive", boom)
        job_id = _start(client, registry)
        assert client.get(f"{API}/{job_id}/rollback").status_code == 409


class TestXlsxDownload:
    def _open(self, response):
        """Load an xlsx response body into an openpyxl workbook."""
        return openpyxl.load_workbook(io.BytesIO(response.content))

    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished run downloads as an xlsx attachment with the right content type."""
        job_id = _start(client, registry)
        response = client.get(f"{API}/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd and f"delete_inactive_orgs_DRYRUN_{job_id[:8]}.xlsx" in cd

    def test_dry_run_sheet_name_and_headers(self, client, stub_work, registry):
        """A dry-run report has a 'Dry Run Preview' sheet with the labelled columns and the row."""
        job_id = _start(client, registry)
        wb = self._open(client.get(f"{API}/{job_id}/download"))
        assert wb.sheetnames == ["Dry Run Preview"]
        ws = wb["Dry Run Preview"]
        header = [c.value for c in ws[1]]
        assert header == [
            "Canvas Course ID", "SIS Course ID", "Course Name", "Enrollment ID", "Canvas User ID",
            "SIS User ID", "SIS Section ID", "Role", "Status", "Detail", "Timestamp",
        ]
        row = dict(zip(header, [c.value for c in ws[2]]))
        assert row["SIS User ID"] == "S1"
        assert row["Status"] == "targeted"
        assert ws.max_row == 2

    def test_real_run_sheet_name(self, client, stub_work, registry):
        """A real run's report sheet is named 'Deletion Results'."""
        job_id = _start(client, registry, {"term_key": "orgs", "dry_run": False})
        response = client.get(f"{API}/{job_id}/download")
        assert self._open(response).sheetnames == ["Deletion Results"]
        assert "_run_" in response.headers["content-disposition"]

    def test_download_with_empty_rows(self, client, registry, monkeypatch, account_id):
        """With no rows, the report still downloads with just the header row."""
        _use_result(monkeypatch, [], _stats(dry_run=False))
        job_id = _start(client, registry)
        response = client.get(f"{API}/{job_id}/download")
        assert response.status_code == 200
        ws = self._open(response)["Deletion Results"]
        assert ws.max_row == 1
        assert ws["A1"].value == "Canvas Course ID"

    def test_unknown_returns_404(self, client):
        """Report download for an unknown job is 404."""
        assert client.get(f"{API}/no-such-id/download").status_code == 404
