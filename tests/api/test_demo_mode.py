"""
Demo mode (DEMO_MODE=1): every tool runs end to end against the built-in
fake Canvas, the browser-login tools are refused with a reason, and demo
settings can never reach a real Canvas.

These tests turn demo mode on for themselves only (the root conftest keeps
it off for everything else).
"""

from __future__ import annotations

import io
import os
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from elearning_shared import demo


# Every variable apply_demo_env() may set or remove.
_DEMO_KEYS = (
    "CANVAS_ENV", "CANVAS_BASE_URL", "CANVAS_TOKEN", "CANVAS_ACCOUNT_ID", "CETL_DATA_DIR", "ZIP_PASSWORD",
    "CACHE_PATH", "LOG_DIR", "ACCOMMODATIONS_AUDIT_DATA_PATH", "GK_ACTIVITY_DATA_PATH", "LPI_MANAGEMENT_DATA_PATH",
    "ACTIVITY_DB_PATH", "PERMISSIONS_PATH", "DASHBOARD_ADMINS", "DASHBOARD_AD_GROUP",
    *(f"CANVAS_{kind}_{tier}" for kind in ("BASE_URL", "TOKEN") for tier in ("BETA", "TEST", "PROD")),
)


def _guard_env(monkeypatch):
    """Let monkeypatch restore every variable apply_demo_env() touches, so nothing leaks into other tests."""
    for key in _DEMO_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def client(monkeypatch, tmp_path):
    """The app in demo mode, with a fresh fake Canvas and a throwaway data folder."""
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setattr(demo, "DEMO_DATA_DIR", tmp_path / "demo-data")
    _guard_env(monkeypatch)
    demo.apply_demo_env()
    demo.reset()
    # Tool data folders are fixed when those modules are first imported; point
    # them at tmp_path so a sample upload can never replace a real stored file.
    from tools.accommodations_audit import report_store
    from tools.gk_student_activity import parents
    from tools.lpi_management import storage
    for module, name in ((report_store, "accommodations_audit"), (parents, "gk_student_activity"),
                         (storage, "lpi_management")):
        monkeypatch.setattr(module, "DATA_DIR", tmp_path / "data" / name)
    from api.main import app
    with TestClient(app) as c:
        yield c
    demo.reset()


def _run(client, path, body, *, base=None):
    """Start a job and wait for it to finish; returns (job_id, status payload)."""
    r = client.post(path, json=body)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    base = base or path
    for _ in range(300):
        status = client.get(f"{base}/{job_id}").json()
        if status["status"] in ("succeeded", "failed", "cancelled"):
            return job_id, status
        time.sleep(0.05)
    raise AssertionError(f"{path} did not finish")


def test_demo_env_overrides_real_credentials(monkeypatch):
    """A real token in .env is replaced, so demo mode can never call a real Canvas."""
    _guard_env(monkeypatch)
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", "https://real.instructure.com")
    monkeypatch.setenv("CANVAS_TOKEN", "real-token")
    monkeypatch.setenv("CANVAS_ENV", "prod")
    monkeypatch.setenv("ACCOMMODATIONS_AUDIT_DATA_PATH", "C:/real/student/data")
    demo.apply_demo_env()
    assert os.environ["CANVAS_BASE_URL"] == demo.DEMO_BASE_URL
    assert os.environ["CANVAS_TOKEN"] == demo.DEMO_TOKEN
    assert "CANVAS_ENV" not in os.environ
    assert "ACCOMMODATIONS_AUDIT_DATA_PATH" not in os.environ


def test_demo_env_does_nothing_when_off(monkeypatch):
    """Without DEMO_MODE the environment is left alone."""
    _guard_env(monkeypatch)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.setenv("CANVAS_TOKEN", "real-token")
    demo.apply_demo_env()
    assert os.environ["CANVAS_TOKEN"] == "real-token"


def test_demo_info_lists_unavailable_tools_and_samples(client):
    info = client.get("/api/demo").json()
    assert info["demo"] is True
    assert set(info["unavailable"]) == {"gradebook_export", "teacher_activity_report", "catechism_assessment"}
    names = {s["name"] for s in info["samples"]}
    assert {"cas_report.xlsx", "gk_parents.csv", "lpi_section_master.xlsx"} <= names


def test_demo_info_off_by_default():
    from api.main import app
    with TestClient(app) as c:
        assert c.get("/api/demo").json() == {"demo": False, "unavailable": {}, "samples": []}
        assert c.get("/api/demo/samples/cas_report.xlsx").status_code == 404


@pytest.mark.parametrize("tool", ["gradebook_export", "teacher_activity_report", "catechism_assessment"])
def test_browser_login_tools_are_refused_with_a_reason(client, tool):
    r = client.post(f"/api/{tool}", json={"term_id": 121, "archive_password": "x"})
    assert r.status_code == 503
    assert r.json()["detail"].startswith("Not available in the demo.")


def test_respondus_update_is_refused_but_its_audit_runs(client):
    r = client.post("/api/respondus_settings/plan", json={"term_ids": [121]})
    assert r.status_code == 503
    assert "source course" in r.json()["detail"]


def test_every_visitor_is_the_demo_admin(client):
    me = client.get("/api/me", headers={"X-Remote-User": "EXAMPLE\\someone"}).json()
    assert me["user"] == demo.DEMO_USER and me["admin"] is True


def test_permissions_page_starts_with_the_made_up_staff(client):
    perms = client.get("/api/permissions").json()
    assert perms["enforced"] is False
    assert {u["name"] for u in perms["users"].values()} == {n for n, _, _ in demo.DEMO_PEOPLE}
    directory = client.get("/api/directory").json()
    assert directory["group"] == demo.DEMO_AD_GROUP
    assert {m["display_name"] for m in directory["members"]} >= {"Maria Rivera", "Demo Visitor"}


def test_permissions_can_be_saved_in_the_demo(client):
    perms = client.get("/api/permissions").json()
    doc = {"revision": perms["revision"], "enforced": True, "roles": perms["roles"], "users": perms["users"]}
    r = client.put("/api/permissions", json=doc)
    assert r.status_code == 200, r.text
    assert client.get("/api/me").json()["admin"] is True  # still an admin once enforced


def test_reading_the_ad_group_is_refused_in_the_demo(client):
    r = client.post("/api/directory/sync")
    assert r.status_code == 503
    assert "made up" in r.json()["detail"]


def test_activity_log_records_the_demo_visitor(client):
    assert client.post("/api/cache/invalidate/terms").status_code == 200
    rows = client.get("/api/activity").json()["rows"]
    assert rows and {row["user"] for row in rows} == {demo.DEMO_USER}


def test_terms_come_from_the_fake_canvas(client):
    names = [t["name"] for t in client.get("/api/terms").json()]
    assert names[:3] == ["Summer 2027", "Spring 2027", "Fall 2026"]


@pytest.mark.parametrize("path,body,rows,minimum", [
    ("/api/canvas_tab_auditor", {"tool_name": "LockDown Browser", "term_ids": [121]}, "rows", 30),
    ("/api/users_without_sis_id", {"verify_logins": True}, "rows", 3),
    ("/api/ms_lti_report", {"term_id": 121}, "rows", 1),
    ("/api/respondus_settings", {"term_ids": [121], "delivery": "all"}, "rows", 30),
    ("/api/tii_clarity_courses", {"terms": [121]}, "rows", 1),
    ("/api/canvas_string_search", {"search_type": "library",
                                   "course_sis_ids": ["202610-HST-106-A", "202610-PSY-105-A", "202610-THE-115-A"]},
     "rows", 1),
    ("/api/delete_inactive", {"term_key": "fall-main", "dry_run": True}, "rows", 10),
    ("/api/publish_courses", {"term_id": 122, "action": "publish", "dry_run": True}, "rows", 30),
    ("/api/ol_student_activity", {"term_id": 121, "level": "both"}, "rows", 50),
    ("/api/gk_student_activity", {"term_id": 122}, "rows", 5),
    ("/api/download_course_content", {"term_id": 118}, "courses", 5),
    ("/api/portfolio_copy", {"profile": "faculty_awards", "dry_run": True}, "rows", 10),
    ("/api/accommodations_audit/extensions", {"term": "121"}, "rows", 10),
    ("/api/accommodations_audit", {"course": "12977"}, "rows", 10),
])
def test_tool_runs_end_to_end(client, path, body, rows, minimum):
    """Each tool finishes against the fake Canvas and returns real-looking rows."""
    base = path.removesuffix("/extensions")
    job_id, status = _run(client, path, body, base=base)
    assert status["status"] == "succeeded", status
    data = client.get(f"{base}/{job_id}/{rows}").json()
    assert len(data) >= minimum


def test_writes_change_the_fake_canvas(client):
    """A live publish changes course state, so the next dry run has nothing left to do."""
    _, status = _run(client, "/api/publish_courses", {"term_id": 122, "action": "publish", "dry_run": False})
    assert status["status"] == "succeeded"
    job_id, _ = _run(client, "/api/publish_courses", {"term_id": 122, "action": "publish", "dry_run": True})
    rows = client.get(f"/api/publish_courses/{job_id}/rows").json()
    assert rows and not [r for r in rows if r["status"] == "dry_run"]


def test_cas_report_sample_drives_the_comparison(client):
    """The sample CAS report matches the fake students: some findings are OK, some are gaps."""
    cas = client.get("/api/demo/samples/cas_report.xlsx")
    assert client.post("/api/accommodations_audit/report", files={"file": ("cas.xlsx", cas.content)}).status_code == 200
    job_id, status = _run(client, "/api/accommodations_audit", {"term": "121"})
    assert status["status"] == "succeeded", status
    kinds = {f["kind"] for f in client.get(f"/api/accommodations_audit/{job_id}/reconciliation").json()["findings"]}
    assert {"ok", "missing"} <= kinds


def test_lpi_runs_on_the_sample_files(client):
    for name, route, field in (("lpi_section_master.xlsx", "section_master", "file"),
                               ("lpi_nat_sci_core.xlsx", "nat_sci_core", "file"),
                               ("evaluation_list_Fa25.csv", "history", "files")):
        data = client.get(f"/api/demo/samples/{name}").content
        assert client.post(f"/api/lpi_management/files/{route}", files={field: (name, data)}).status_code == 200
    r = client.post("/api/lpi_management/run")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "request_list_online.csv" in names
