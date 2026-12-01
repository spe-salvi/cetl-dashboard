"""Stored-report endpoints, report-scoped flag, and comparison endpoints."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_cache, get_canvas, get_job_registry
from api.main import app
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.accommodations_audit import report_store
from tests.api.test_accommodations_audit_routes import _gold_standard_bytes

BASE = "/api/accommodations_audit"


def _approved_row(student="S1", course="Intro (THE 115 OL C)", label="Extended Test Time 2x"):
    """One approved report row; defaults to student S1 with 2x extra time in THE 115 OL C."""
    return [
        f"R-{student}", "Last", "First", "a@b.edu", student, "Approved", "Fall 2026", "No",
        course, "Prof", None, None, "Fall 2026", "Online", label, None,
    ]


@pytest.fixture(autouse=True)
def isolated_report_dir(tmp_path, monkeypatch):
    """Point the stored-report directory at a temp dir for every test."""
    monkeypatch.setattr(report_store, "DATA_DIR", tmp_path / "audit")
    monkeypatch.setattr(report_store, "_parse_cache", None)


@pytest.fixture
def seen_requests(monkeypatch):
    """Replace run_audit with a stub that records the request data it was given."""
    seen = []

    async def _stub(job, request_data, *, canvas, cache):
        """Record the request and finish with no rows."""
        seen.append(request_data)
        return {"rows": [], "metrics": {}}

    monkeypatch.setattr("tools.accommodations_audit.routes.run_audit", _stub)
    return seen


@pytest.fixture
def registry():
    """Fresh JobRegistry per test."""
    return JobRegistry()


@pytest.fixture
def client(registry):
    """TestClient with the registry, cache and Canvas dependencies overridden."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_cache] = lambda: object()
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _upload(client, rows=None, name="report.xlsx"):
    """Upload a report built from *rows* to POST /report."""
    data = _gold_standard_bytes(rows if rows is not None else [_approved_row()])
    return client.post(f"{BASE}/report", files={"file": (name, data, "application/octet-stream")})


# --- /report ----------------------------------------------------------------

def test_no_report_stored_initially(client):
    """GET /report returns null before anything is uploaded."""
    assert client.get(f"{BASE}/report").json() == {"report": None}


def test_upload_get_replace_delete(client):
    """A report can be uploaded, read back, replaced by a newer one, and deleted."""
    r = _upload(client, [_approved_row("S1"), _approved_row("S2", label="Housing thing")])
    assert r.status_code == 200
    body = r.json()
    assert body["filename"] == "report.xlsx"
    assert (body["total_rows"], body["approved_rows"], body["canvas_relevant_rows"]) == (2, 2, 1)

    assert client.get(f"{BASE}/report").json()["report"]["filename"] == "report.xlsx"

    _upload(client, [_approved_row("S3")], name="newer.xlsx")
    assert client.get(f"{BASE}/report").json()["report"]["filename"] == "newer.xlsx"

    assert client.delete(f"{BASE}/report").json() == {"deleted": True}
    assert client.get(f"{BASE}/report").json() == {"report": None}


def test_bad_uploads_are_rejected_and_keep_the_stored_report(client):
    """A non-xlsx or corrupt upload is a 422 and the previously stored report survives."""
    _upload(client, name="good.xlsx")
    assert client.post(
        f"{BASE}/report", files={"file": ("x.csv", b"a,b", "text/csv")},
    ).status_code == 422
    assert client.post(
        f"{BASE}/report", files={"file": ("x.xlsx", b"not a zip", "application/octet-stream")},
    ).status_code == 422
    assert client.get(f"{BASE}/report").json()["report"]["filename"] == "good.xlsx"


# --- scope flag ---------------------------------------------------------------

def _post(client, **body):
    """POST an audit request and assert it was accepted."""
    r = client.post(BASE, json=body)
    assert r.status_code == 202, r.text


def test_term_only_with_report_is_report_scoped(client, seen_requests):
    """A term-only audit with a stored report is flagged report_scoped."""
    _upload(client)
    _post(client, term="121")
    assert seen_requests[-1]["report_scoped"] is True


def test_sweep_term_opts_out(client, seen_requests):
    """sweep_term turns a term-only audit back into a full-term sweep."""
    _upload(client)
    _post(client, term="121", sweep_term=True)
    assert seen_requests[-1]["report_scoped"] is False


@pytest.mark.parametrize("extra", [{"course": "15435"}, {"user": "99118"}, {"course": "1", "quiz": "2"}])
def test_explicit_searches_are_never_report_scoped(client, seen_requests, extra):
    """Course, user, or quiz searches are never report-scoped, even with a report stored."""
    _upload(client)
    _post(client, term="121", **extra)
    assert seen_requests[-1]["report_scoped"] is False


def test_term_only_without_report_is_a_plain_term_audit(client, seen_requests):
    """Without a stored report a term-only audit is a plain term sweep."""
    _post(client, term="121")
    assert seen_requests[-1]["report_scoped"] is False


# --- comparison endpoints ------------------------------------------------------

def _fake_registry(result, status=JobStatus.SUCCEEDED):
    """A registry stand-in holding one job 'j1' with the given result and status."""
    job = SimpleNamespace(status=status, result=result)
    return SimpleNamespace(get=lambda job_id: job if job_id == "j1" else None)


def _audit_rows():
    """One finished audit row: S1 has extra time on Quiz 1 in THE-115-OL-C."""
    return [{
        "course_id": 1, "quiz_id": 10, "user_id": 11, "item_id": None, "engine": "new",
        "accommodation_type": "extra_time", "has_accommodation": True, "details": {},
        "sis_course_id": "202610-THE-115-OL-C", "sis_user_id": "S1",
        "course_name": "Intro", "quiz_title": "Quiz 1", "user_name": "First Last",
    }]


def test_reconcile_uses_stored_report_when_no_file_is_sent(client):
    """POST /reconcile without a file compares against the stored report."""
    _upload(client)
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry(
        {"rows": _audit_rows(), "scope_mode": "course", "course_given": True}
    )
    r = client.post(f"{BASE}/j1/reconcile")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["ok"] == 1
    assert body["report_filename"] == "report.xlsx"
    assert body["scope"]["mode"] == "course"


def test_reconcile_without_any_report_is_422(client):
    """POST /reconcile with no file and nothing stored is a 422."""
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry({"rows": []})
    assert client.post(f"{BASE}/j1/reconcile").status_code == 422


def test_reconciliation_endpoint_serves_the_automatic_comparison(client):
    """GET /reconciliation returns the comparison that ran with the audit."""
    _upload(client)
    comparison = {
        "findings": [{
            "kind": "ok", "accommodation_type": "extra_time", "student_id": "S1",
            "student_name": "First Last", "course_key": "THE-115-OL-C", "course_id": 1,
            "course_name": "Intro", "quiz_id": 10, "quiz_title": "Quiz 1",
            "request_id": "R-S1", "note": None,
        }],
        "summary": {"approved_canvas_relevant": 1, "ok": 1, "missing": 0, "extra": 0,
                    "ambiguous_course": 0, "unmatched_student": 0, "course_not_in_scope": 0},
        "scope": {"mode": "report", "report_rows_total": 1, "report_rows_compared": 1,
                  "report_rows_out_of_scope": 0, "unresolved_course_keys": []},
    }
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry(
        {"rows": [], "reconciliation": comparison}
    )
    r = client.get(f"{BASE}/j1/reconciliation")
    assert r.status_code == 200
    assert r.json()["summary"]["ok"] == 1
    assert r.json()["gold_standard_load"]["canvas_relevant_rows"] == 1


def test_reconciliation_endpoint_404_when_audit_had_no_report(client):
    """GET /reconciliation is a 404 when the audit wasn't compared."""
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry({"rows": [], "reconciliation": None})
    assert client.get(f"{BASE}/j1/reconciliation").status_code == 404


def test_job_snapshot_omits_findings_but_notes_they_exist(client):
    """The job snapshot drops the findings list but sets has_reconciliation."""
    class Job:
        """A finished job carrying an (empty) reconciliation."""
        status = JobStatus.SUCCEEDED
        result = {"rows": [], "reconciliation": {"findings": []}}
        def snapshot(self):
            """Return the snapshot dict the route post-processes."""
            return {"status": "succeeded", "result": dict(self.result)}
    app.dependency_overrides[get_job_registry] = lambda: SimpleNamespace(get=lambda _id: Job())
    snap = client.get(f"{BASE}/j1").json()
    assert snap["result"]["has_reconciliation"] is True
    assert "reconciliation" not in snap["result"]


# --- one-off upload through /reconcile (the pre-existing path) ----------------

def _use_job(result):
    """Make the registry return a finished job 'j1' with *result*."""
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry(result)


def test_reconcile_with_an_uploaded_file_still_works_and_beats_the_stored_one(client):
    """An uploaded file is used instead of the stored report."""
    _upload(client, [_approved_row("S9")], name="stored.xlsx")           # stored: wouldn't match
    _use_job({"rows": _audit_rows(), "scope_mode": "course", "course_given": True})
    data = _gold_standard_bytes([_approved_row("S1")])
    r = client.post(f"{BASE}/j1/reconcile", files={"gold_standard_file": ("one_off.xlsx", data, "application/octet-stream")})
    assert r.status_code == 200
    assert r.json()["report_filename"] == "one_off.xlsx"
    assert r.json()["summary"]["ok"] == 1


@pytest.mark.parametrize("name,content", [("a.csv", b"x"), ("a.xlsx", b"not a zip")])
def test_reconcile_rejects_bad_uploads(client, name, content):
    """A wrong extension or a corrupt workbook is a 422."""
    _use_job({"rows": []})
    r = client.post(f"{BASE}/j1/reconcile", files={"gold_standard_file": (name, content, "application/octet-stream")})
    assert r.status_code == 422


def test_reconcile_on_a_running_job_is_409(client):
    """Reconciling a job that is still running is a 409."""
    app.dependency_overrides[get_job_registry] = lambda: _fake_registry({}, status=JobStatus.RUNNING)
    assert client.post(f"{BASE}/j1/reconcile").status_code == 409
