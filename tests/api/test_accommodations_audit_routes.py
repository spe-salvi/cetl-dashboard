"""Tests for the accommodations_audit router — endpoint contracts, not audit logic."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_cache, get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry


# ---------------------------------------------------------------------------
# Fixtures: a registry per test + a stub audit that doesn't touch Canvas
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def isolated_report_dir(tmp_path, monkeypatch):
    """Point the stored-report directory at a temp dir so a real stored report can't leak in."""
    from tools.accommodations_audit import report_store

    monkeypatch.setattr(report_store, "DATA_DIR", tmp_path / "audit")
    monkeypatch.setattr(report_store, "_parse_cache", None)


@pytest.fixture
def registry():
    """Fresh JobRegistry per test."""
    return JobRegistry()


@pytest.fixture
def stub_work(monkeypatch):
    """
    Replace run_audit with a stub that mimics the shape without doing any
    Canvas work. Every route test that submits a job uses this — we're
    validating the router, not the audit pipeline.
    """
    async def _stub(job, request_data, *, canvas, cache):
        """Emit start/progress and finish with one extra-time row, without touching Canvas."""
        job.emit("start", total=1, engines=request_data.get("engine", "all"))
        await asyncio.sleep(0)
        job.emit("progress", completed=1, total=1, pct=100, desc="stubbed")
        return {
            "rows": [
                {"course_id": 1, "quiz_id": 2, "user_id": 3, "engine": "new",
                 "accommodation_type": "extra_time", "has_accommodation": True,
                 "details": {}, "completed": False, "attempts_left": None,
                 "enrollment_term_id": None, "term_name": None,
                 "course_name": None, "course_code": None, "sis_course_id": None,
                 "quiz_title": None, "quiz_due_at": None, "quiz_lock_at": None,
                 "user_name": None, "sis_user_id": "SIS-123",
                 "item_id": None},
            ],
            "metrics": {"row_count": 1, "elapsed_seconds": 0.01},
        }

    monkeypatch.setattr(
        "tools.accommodations_audit.routes.run_audit",
        _stub,
    )
    return _stub


@pytest.fixture
def client(registry):
    """TestClient with dependencies overridden — no lifespan, no real cache/canvas."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_cache] = lambda: object()   # stub — orchestration stub doesn't touch it
    app.dependency_overrides[get_canvas] = lambda: object()  # stub — orchestration stub doesn't touch it
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# POST — scope validation
# ---------------------------------------------------------------------------

class TestPostScopeValidation:
    """POST validation: which scope combinations are accepted or rejected."""
    def test_empty_scope_returns_422(self, client, stub_work):
        """A request with no term, course, quiz or user is rejected with 422."""
        response = client.post("/api/accommodations_audit", json={})
        assert response.status_code == 422
        assert "at least one scope field" in response.json()["detail"]

    def test_quiz_without_course_returns_422(self, client, stub_work):
        """A quiz on its own is rejected: quiz lookups need a course."""
        response = client.post(
            "/api/accommodations_audit",
            json={"quiz": "42"},
        )
        assert response.status_code == 422
        assert "requires a course" in response.json()["detail"]

    @pytest.mark.parametrize("path", ["/api/accommodations_audit", "/api/accommodations_audit/extensions"])
    def test_course_name_without_term_returns_422(self, client, stub_work, path):
        """A course name is only searched within a term, so it's rejected before any job starts."""
        response = client.post(path, json={"course": "CHM-115", "types": ["extra_time"]})
        assert response.status_code == 422
        assert "needs a term" in response.json()["detail"]

    def test_course_name_with_term_is_accepted(self, client, stub_work):
        """With a term, a course name starts a job."""
        response = client.post(
            "/api/accommodations_audit",
            json={"course": "CHM-115", "term": "Spring 2026", "types": ["extra_time"]},
        )
        assert response.status_code == 202

    def test_term_only_is_accepted(self, client, stub_work):
        """A term name alone starts a job."""
        response = client.post(
            "/api/accommodations_audit",
            json={"term": "Fall 2025"},
        )
        assert response.status_code == 202

    def test_course_only_is_accepted(self, client, stub_work):
        """A course ID alone starts a job."""
        response = client.post(
            "/api/accommodations_audit",
            json={"course": "12345"},
        )
        assert response.status_code == 202

    def test_user_only_is_accepted(self, client, stub_work):
        """A user search alone starts a job."""
        response = client.post(
            "/api/accommodations_audit",
            json={"user": "smith"},
        )
        assert response.status_code == 202

    def test_quiz_with_course_is_accepted(self, client, stub_work):
        """A quiz together with its course starts a job."""
        response = client.post(
            "/api/accommodations_audit",
            json={"course": "12345", "quiz": "42"},
        )
        assert response.status_code == 202

    def test_unknown_engine_returns_422(self, client, stub_work):
        """An engine other than new/classic/all is rejected by request validation."""
        response = client.post("/api/accommodations_audit", json={"course": "1", "engine": "legacy"})
        assert response.status_code == 422

    def test_unknown_accommodation_type_returns_422(self, client, stub_work):
        """An accommodation type the tool doesn't audit is rejected by request validation."""
        response = client.post("/api/accommodations_audit", json={"course": "1", "types": ["housing"]})
        assert response.status_code == 422

    def test_request_defaults_reach_the_audit(self, client, registry, monkeypatch):
        """Omitted engine/types default to all engines and all three types, not report-scoped."""
        seen = []

        async def _capture(job, request_data, *, canvas, cache):
            """Record what the route handed to the audit."""
            seen.append(request_data)
            return {"rows": []}

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _capture)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)

        assert seen[0]["engine"] == "all"
        assert seen[0]["types"] == ["extra_time", "split_test", "spell_check"]
        assert seen[0]["report_scoped"] is False


# ---------------------------------------------------------------------------
# POST — response shape
# ---------------------------------------------------------------------------

class TestPostResponseShape:
    """What POST returns and where the job ends up."""
    def test_returns_202_and_job_id(self, client, stub_work):
        """POST answers 202 with a non-empty job_id string."""
        response = client.post(
            "/api/accommodations_audit",
            json={"course": "12345"},
        )
        assert response.status_code == 202
        payload = response.json()
        assert "job_id" in payload
        assert isinstance(payload["job_id"], str)
        assert len(payload["job_id"]) > 0

    def test_job_lands_in_registry(self, client, stub_work, registry):
        """The new job is registered under the accommodations_audit tool name."""
        response = client.post(
            "/api/accommodations_audit",
            json={"course": "12345"},
        )
        job_id = response.json()["job_id"]
        assert registry.get(job_id) is not None
        assert registry.get(job_id).tool == "accommodations_audit"


# ---------------------------------------------------------------------------
# GET /{id} — snapshot
# ---------------------------------------------------------------------------

class TestGetJob:
    """GET /{job_id} status snapshots."""
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job ID is a 404."""
        response = client.get("/api/accommodations_audit/no-such-id")
        assert response.status_code == 404

    def test_returns_snapshot(self, client, stub_work):
        """A known job returns its id, tool and a status."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        response = client.get(f"/api/accommodations_audit/{job_id}")
        assert response.status_code == 200
        payload = response.json()
        assert payload["id"] == job_id
        assert payload["tool"] == "accommodations_audit"
        assert payload["status"] in ("pending", "running", "succeeded")

    def test_rows_collapsed_to_row_count(self, client, stub_work, registry):
        """The snapshot swaps the full rows list for a row_count summary."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        # Wait for the stub to finish.
        wait_for_job(registry, job_id)

        response = client.get(f"/api/accommodations_audit/{job_id}")
        result = response.json().get("result")
        assert result is not None
        assert "rows" not in result
        assert result["row_count"] == 1


# ---------------------------------------------------------------------------
# GET /{id}/rows
# ---------------------------------------------------------------------------

class TestGetRows:
    """GET /{job_id}/rows."""
    def test_unknown_returns_404(self, client, stub_work):
        """Rows for an unknown job are a 404."""
        response = client.get("/api/accommodations_audit/no-such/rows")
        assert response.status_code == 404

    def test_incomplete_returns_409(self, client, stub_work, registry):
        # Submit a job that never finishes so we can query mid-flight.
        """Rows for a job still running are a 409."""
        async def hang(job, request_data, *, canvas, cache):
            """Never finish within the test."""
            await asyncio.sleep(10)
            return {"rows": [], "metrics": {}}

        import tools.accommodations_audit.routes as routes_mod
        routes_mod.run_audit = hang

        try:
            job_id = client.post(
                "/api/accommodations_audit", json={"course": "1"},
            ).json()["job_id"]
            response = client.get(f"/api/accommodations_audit/{job_id}/rows")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_completed_returns_rows(self, client, stub_work, registry):
        """A finished job returns its rows as a JSON list."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        wait_for_job(registry, job_id)

        response = client.get(f"/api/accommodations_audit/{job_id}/rows")
        assert response.status_code == 200
        payload = response.json()
        assert isinstance(payload, list)
        assert len(payload) == 1
        assert payload[0]["has_accommodation"] is True


# ---------------------------------------------------------------------------
# DELETE — cancellation
# ---------------------------------------------------------------------------

class TestDelete:
    """DELETE /{job_id} cancellation."""
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete("/api/accommodations_audit/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """Cancelling a job that already finished is a 409."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        wait_for_job(registry, job_id)

        response = client.delete(f"/api/accommodations_audit/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, monkeypatch):
        """Cancelling a running audit returns 200 and the job ends up cancelled."""
        async def hang(job, request_data, *, canvas, cache):
            """Never finish within the test."""
            await asyncio.sleep(10)

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", hang)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]

        response = client.delete(f"/api/accommodations_audit/{job_id}")
        assert response.status_code == 200
        assert response.json()["job_id"] == job_id
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status.value == "cancelled"


# ---------------------------------------------------------------------------
# GET /{id}/stream — SSE
# ---------------------------------------------------------------------------

class TestSSEStream:
    """GET /{job_id}/stream server-sent events."""
    def test_unknown_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        response = client.get("/api/accommodations_audit/no-such/stream")
        assert response.status_code == 404

    def test_stream_yields_events(self, client, stub_work):
        """The stream is text/event-stream and ends with a result event after start and progress."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        with client.stream("GET", f"/api/accommodations_audit/{job_id}/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            events = []
            for line in r.iter_lines():
                if not line:
                    continue
                if line.startswith("data:"):
                    events.append(json.loads(line[len("data:"):].strip()))
                if any(e.get("type") == "result" for e in events):
                    break

        types = [e["type"] for e in events]
        assert "start" in types
        assert "progress" in types
        assert types[-1] == "result"


# ---------------------------------------------------------------------------
# GET /{id}/download — Excel file
# ---------------------------------------------------------------------------

class TestDownload:
    """GET /{job_id}/download Excel export."""
    def test_unknown_returns_404(self, client, stub_work):
        """Downloading for an unknown job is a 404."""
        response = client.get("/api/accommodations_audit/no-such/download")
        assert response.status_code == 404

    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A finished job downloads as an xlsx attachment named after the job."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]

        wait_for_job(registry, job_id)

        response = client.get(f"/api/accommodations_audit/{job_id}/download")
        assert response.status_code == 200
        # xlsx files start with PK (zip signature) — anything else means an error page.
        assert response.content[:2] == b"PK"
        assert "spreadsheetml" in response.headers["content-type"]
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert f'accommodations_audit_{job_id[:8]}.xlsx' in cd

    def test_xlsx_audit_sheet_has_row_data_and_flattened_details(self, client, registry, monkeypatch):
        """The Audit sheet has one row per audit row, with details keys spread into columns."""
        import io
        import openpyxl

        async def _stub(job, request_data, *, canvas, cache):
            """Finish with one extra-time row whose details carry the multiplier."""
            return {"rows": [{
                "course_id": 1, "quiz_id": 2, "user_id": 3, "item_id": None, "engine": "new",
                "accommodation_type": "extra_time", "has_accommodation": True,
                "details": {"timer_multiplier_value": 1.5}, "sis_user_id": "S1",
                "course_name": "Ethics – Online", "user_name": "Smith, Jo",
            }]}

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)

        wb = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/accommodations_audit/{job_id}/download").content))
        assert wb.sheetnames == ["Audit"]
        ws = wb["Audit"]
        header = [c.value for c in ws[1]]
        assert "details" not in header
        assert "timer_multiplier_value" in header
        values = dict(zip(header, [c.value for c in ws[2]]))
        assert values["timer_multiplier_value"] == 1.5
        assert values["course_name"] == "Ethics – Online"
        assert values["has_accommodation"] is True
        assert ws.max_row == 2

    def test_xlsx_includes_report_comparison_sheet_when_findings_exist(self, client, registry, monkeypatch):
        """An audit compared against the stored report adds a 'Report comparison' sheet of findings."""
        import io
        import openpyxl

        async def _stub(job, request_data, *, canvas, cache):
            """Finish with no rows but one 'missing' finding."""
            return {"rows": [], "reconciliation": {"findings": [
                {"kind": "missing", "student_id": "S1", "course_key": "PHL-212-OL-C"},
            ]}}

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)

        wb = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/accommodations_audit/{job_id}/download").content))
        assert wb.sheetnames == ["Audit", "Report comparison"]
        ws = wb["Report comparison"]
        assert [c.value for c in ws[1]] == ["kind", "student_id", "course_key"]
        assert [c.value for c in ws[2]] == ["missing", "S1", "PHL-212-OL-C"]

    def test_empty_result_downloads_an_empty_audit_sheet(self, client, registry, monkeypatch):
        """A job with no rows still downloads a valid workbook with an empty Audit sheet."""
        import io
        import openpyxl

        async def _stub(job, request_data, *, canvas, cache):
            """Finish with nothing found."""
            return {"rows": []}

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/accommodations_audit/{job_id}/download")
        assert response.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Audit"]
        assert wb["Audit"].max_row == 1 and wb["Audit"]["A1"].value is None

    def test_incomplete_returns_409(self, client, registry, monkeypatch):
        """Downloading before the job finishes is a 409, not a half-built file."""
        async def hang(job, request_data, *, canvas, cache):
            """Never finish within the test."""
            await asyncio.sleep(10)

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", hang)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        try:
            assert client.get(f"/api/accommodations_audit/{job_id}/download").status_code == 409
        finally:
            registry.get(job_id).cancel()


# ---------------------------------------------------------------------------
# POST /{id}/reconcile — gold standard upload
# ---------------------------------------------------------------------------

def _gold_standard_bytes(rows=None):
    """Build a minimal, valid gold-standard xlsx in memory."""
    import io
    import openpyxl

    header = [
        "Request #", "Last Name", "First Name", "Email", "Student ID",
        "Approved", "Semester", "Nonacademic", "Course", "Instructor",
        "Start Date", "End Date", "Semester", "Campus",
        "Requested Accommodation", "Approved",
    ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Online Courses + Semester Reque"
    ws.append(header)
    for row in (rows or []):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.read()


def _approved_row(sid="SIS-123", accommodation="Extended Test Time 1.5x"):
    """One approved extra-time report row for PHL 212 OL C."""
    return [
        "R1", "Smith", "Jo", "jo@x.edu", sid, "Approved", "Fall 26", "No",
        "Course (PHL 212 OL C)", "I. Structor", None, None, "Fall 26", "OL",
        accommodation, None,
    ]


class TestReconcile:
    """POST /{job_id}/reconcile with an uploaded report file."""
    def test_unknown_job_returns_404(self, client, stub_work):
        """Reconciling an unknown job is a 404."""
        files = {"gold_standard_file": ("report.xlsx", _gold_standard_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        response = client.post("/api/accommodations_audit/no-such/reconcile", files=files)
        assert response.status_code == 404

    def test_incomplete_job_returns_409(self, client, stub_work, registry):
        """Reconciling a job still running is a 409."""
        async def hang(job, request_data, *, canvas, cache):
            """Never finish within the test."""
            await asyncio.sleep(10)
            return {"rows": [], "metrics": {}}

        import tools.accommodations_audit.routes as routes_mod
        routes_mod.run_audit = hang

        try:
            job_id = client.post(
                "/api/accommodations_audit", json={"course": "1"},
            ).json()["job_id"]
            files = {"gold_standard_file": ("report.xlsx", _gold_standard_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            response = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files)
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_non_xlsx_filename_returns_422(self, client, stub_work, registry):
        """A non-.xlsx upload is rejected with 422."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        files = {"gold_standard_file": ("report.csv", b"not,an,xlsx", "text/csv")}
        response = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files)
        assert response.status_code == 422

    def test_corrupt_xlsx_returns_422(self, client, stub_work, registry):
        """A file named .xlsx that isn't a workbook is rejected with 422."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        files = {"gold_standard_file": ("report.xlsx", b"not a real xlsx file", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        response = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files)
        assert response.status_code == 422

    def test_valid_upload_returns_reconciliation(self, client, stub_work, registry):
        """A report row for a course the audit didn't cover is counted out of scope, not compared."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        gold_bytes = _gold_standard_bytes([_approved_row(sid="SIS-123")])
        files = {"gold_standard_file": ("report.xlsx", gold_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        response = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files)

        assert response.status_code == 200
        payload = response.json()
        assert "findings" in payload
        assert "summary" in payload
        assert "gold_standard_load" in payload
        assert payload["gold_standard_load"]["approved_rows"] == 1
        assert payload["gold_standard_load"]["canvas_relevant_rows"] == 1
        # The report is first narrowed to the courses the audit covered
        # (report_scope.build_comparison). The stub's row has
        # sis_course_id=None, so no course was covered and the report row
        # is counted as out of scope rather than compared.
        assert payload["findings"] == []
        assert payload["scope"]["mode"] == "term"
        assert payload["scope"]["report_rows_total"] == 1
        assert payload["scope"]["report_rows_compared"] == 0
        assert payload["scope"]["report_rows_out_of_scope"] == 1
        assert payload["report_filename"] == "report.xlsx"

    def test_upload_matching_audited_course_yields_ok_finding(self, client, registry, monkeypatch):
        """A report row for a student+course the audit covered, with extra time set, is 'ok'."""
        async def _stub(job, request_data, *, canvas, cache):
            """Finish with one PHL-212-OL-C extra-time row for student SIS-123."""
            return {
                "rows": [{
                    "course_id": 1, "quiz_id": 2, "user_id": 3, "item_id": None,
                    "engine": "new", "accommodation_type": "extra_time",
                    "has_accommodation": True, "details": {},
                    "sis_course_id": "202610-PHL-212-OL-C", "sis_user_id": "SIS-123",
                    "course_name": "Ethics", "quiz_title": "Quiz 1", "user_name": "Jo Smith",
                }],
                "metrics": {}, "scope_mode": "course", "course_given": True,
            }

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)

        gold_bytes = _gold_standard_bytes([_approved_row(sid="SIS-123")])
        files = {"gold_standard_file": ("report.xlsx", gold_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        payload = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files).json()

        assert [f["kind"] for f in payload["findings"]] == ["ok"]
        finding = payload["findings"][0]
        assert finding["course_key"] == "PHL-212-OL-C"
        assert finding["quiz_id"] == 2
        assert finding["request_id"] == "R1"
        assert payload["summary"]["ok"] == 1
        assert payload["scope"]["report_rows_compared"] == 1

    def test_no_approved_rows_returns_empty_findings(self, client, stub_work, registry):
        """A report with no rows yields no findings at all."""
        job_id = client.post(
            "/api/accommodations_audit", json={"course": "1"},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        gold_bytes = _gold_standard_bytes([])  # no data rows at all
        files = {"gold_standard_file": ("report.xlsx", gold_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        response = client.post(f"/api/accommodations_audit/{job_id}/reconcile", files=files)

        assert response.status_code == 200
        payload = response.json()
        assert payload["gold_standard_load"]["total_rows"] == 0
        # The stub's audit row has has_accommodation=True but sis_course_id
        # is None, so no course key can be derived and the row never enters
        # the index reconciliation compares against — no findings at all,
        # not even "extra". This confirms the endpoint runs reconciliation
        # against real row data rather than always finding something.
        assert payload["findings"] == []
        assert payload["summary"]["extra"] == 0


# ---------------------------------------------------------------------------
# POST /extensions — the stand-alone extensions & attempts report
# ---------------------------------------------------------------------------

def _ext_row(kind="date_extension", **details):
    """One serialised extensions-report row for Jo Smith on Quiz 1."""
    return {
        "course_id": 10, "quiz_id": 100, "user_id": 1, "item_id": None, "engine": "classic",
        "accommodation_type": kind, "has_accommodation": True, "details": details,
        "completed": None, "attempts_left": None, "enrollment_term_id": 5,
        "term_name": "Fall 2026", "course_name": "Ethics", "course_code": "PHL 212",
        "sis_course_id": "202610-PHL-212-OL-C", "quiz_title": "Quiz 1",
        "quiz_due_at": "2026-03-01T04:59:00Z", "quiz_lock_at": None,
        "user_name": "Smith, Jo", "sis_user_id": "S1",
    }


@pytest.fixture
def stub_extensions(monkeypatch):
    """Replace run_extensions_report with a stub returning one extension and one attempts row."""
    seen = []

    async def _stub(job, request_data, *, canvas, cache):
        """Record the request and return a fixed extensions result."""
        seen.append(request_data)
        job.emit("start", total=1, engines=["classic"])
        return {
            "report_kind": "extensions",
            "rows": [
                _ext_row(due_at="2026-03-04T04:59:00Z", unlock_at=None, lock_at=None,
                         compared_to_everyone="later"),
                _ext_row("extra_attempt", extra_attempts=2),
            ],
            "metrics": {}, "warnings": [], "reconciliation": None,
        }

    monkeypatch.setattr("tools.accommodations_audit.routes.run_extensions_report", _stub)
    return seen


class TestExtensionsReport:
    """POST /extensions and how the job's results are served."""

    def test_empty_scope_returns_422(self, client, stub_extensions):
        """Same scope rule as the audit: at least one field."""
        response = client.post("/api/accommodations_audit/extensions", json={})
        assert response.status_code == 422
        assert "at least one scope field" in response.json()["detail"]

    def test_quiz_without_course_returns_422(self, client, stub_extensions):
        """A quiz needs its course."""
        response = client.post("/api/accommodations_audit/extensions", json={"quiz": "5"})
        assert response.status_code == 422

    def test_types_are_not_part_of_the_request(self, client, registry, stub_extensions):
        """The report always covers extensions and attempts; only scope and engine are sent on."""
        job_id = client.post("/api/accommodations_audit/extensions",
                             json={"term": "Fall 2026", "engine": "new"}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert stub_extensions[0] == {"term": "Fall 2026", "course": None, "quiz": None,
                                      "user": None, "engine": "new"}

    def test_rows_are_served(self, client, registry, stub_extensions):
        """GET /rows returns the extension rows like audit rows."""
        job_id = client.post("/api/accommodations_audit/extensions", json={"course": "10"}).json()["job_id"]
        wait_for_job(registry, job_id)
        rows = client.get(f"/api/accommodations_audit/{job_id}/rows").json()
        assert [r["accommodation_type"] for r in rows] == ["date_extension", "extra_attempt"]

    def test_download_is_a_readable_extensions_sheet(self, client, registry, stub_extensions):
        """The download is one 'Extensions & attempts' sheet with plain-language columns."""
        import io
        import openpyxl

        job_id = client.post("/api/accommodations_audit/extensions", json={"course": "10"}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/accommodations_audit/{job_id}/download")
        assert response.status_code == 200
        assert "quiz_extensions_attempts_" in response.headers["content-disposition"]

        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Extensions & attempts"]
        ws = wb["Extensions & attempts"]
        header = [c.value for c in ws[1]]
        by_col = [dict(zip(header, [c.value for c in row])) for row in ws.iter_rows(min_row=2)]
        assert by_col[0]["Granted"] == "Date extension"
        assert by_col[0]["Student due"] == "2026-03-04T04:59:00Z"
        assert by_col[0]["Usual due"] == "2026-03-01T04:59:00Z"
        assert by_col[0]["Usual dates from"] == "Everyone"
        assert by_col[1]["Usual dates from"] is None
        assert "Compared to everyone" not in header
        assert by_col[1]["Granted"] == "Additional attempts"
        assert by_col[1]["Extra attempts"] == 2

    def test_reconcile_is_refused(self, client, registry, stub_extensions):
        """There's no standard for this report, so comparing it is a 409."""
        job_id = client.post("/api/accommodations_audit/extensions", json={"course": "10"}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.post(f"/api/accommodations_audit/{job_id}/reconcile")
        assert response.status_code == 409


class TestComparisonTypes:
    """The CAS comparison's type choices after the split-test change."""

    def test_extra_attempt_is_rejected(self, client, stub_work):
        """Extra attempts moved to the extensions report; asking the comparison for them is a 422."""
        response = client.post("/api/accommodations_audit", json={"course": "1", "types": ["extra_attempt"]})
        assert response.status_code == 422

    def test_split_test_is_accepted(self, client, stub_work):
        """split_test is a comparison type."""
        response = client.post("/api/accommodations_audit", json={"course": "1", "types": ["split_test"]})
        assert response.status_code == 202

    def test_no_types_returns_422(self, client, stub_work):
        """An empty type list has nothing to compare."""
        response = client.post("/api/accommodations_audit", json={"course": "1", "types": []})
        assert response.status_code == 422
        assert "at least one accommodation type" in response.json()["detail"]

    def test_snapshot_hides_the_quiz_catalog(self, client, registry, monkeypatch):
        """The quiz list kept for later comparisons isn't sent with every status poll."""
        async def _stub(job, request_data, *, canvas, cache):
            """Finish with a catalog in the result."""
            return {"rows": [], "quiz_catalog": [{"quiz_id": 1}], "reconciliation": None}

        monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
        job_id = client.post("/api/accommodations_audit", json={"course": "1"}).json()["job_id"]
        wait_for_job(registry, job_id)
        result = client.get(f"/api/accommodations_audit/{job_id}").json()["result"]
        assert "quiz_catalog" not in result
        assert result["row_count"] == 0
