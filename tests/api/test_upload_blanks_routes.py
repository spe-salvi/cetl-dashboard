"""Tests for the upload_blanks router: the pickers, preview and upload job, end to end against a fake Canvas."""

from __future__ import annotations

import asyncio
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from elearning_shared.jobs import JobRegistry
from tests.api.conftest import wait_for_job
from tools.upload_blanks import service
from tools.upload_blanks.tests.fake_canvas import ASSIGNMENT_ID, COURSE_ID, FakeCanvas

API = "/api/upload_blanks"


@pytest.fixture
def fake():
    """A fresh fake Canvas, with an empty search cache."""
    service.clear_list_cache()
    return FakeCanvas()


@pytest.fixture
def registry():
    """A fresh job registry for each test."""
    return JobRegistry()


@pytest.fixture
def client(fake, registry):
    """A TestClient whose Canvas is the fake and whose jobs go to ``registry``."""
    app.dependency_overrides[get_canvas] = fake.client
    app.dependency_overrides[get_job_registry] = lambda: registry
    with TestClient(app) as c:
        yield c


def _upload_body(student_ids=(1, 2, 3), omit_ids=()):
    """A POST body for starting an upload."""
    return {"course_id": COURSE_ID, "assignment_id": ASSIGNMENT_ID,
            "student_ids": list(student_ids), "omit_ids": list(omit_ids)}


class TestPickers:
    def test_terms(self, client):
        """Terms come back newest first with the current one flagged."""
        terms = client.get(f"{API}/terms").json()
        assert terms[0]["name"] == "Fall 2099"
        assert [t["name"] for t in terms if t["current"]] == ["Fall 2026"]

    def test_course_search(self, client):
        """A course code search returns the match."""
        body = client.get(f"{API}/courses", params={"query": "HST-106"}).json()
        assert body["match"]["id"] == COURSE_ID

    def test_short_course_query_is_422_with_text(self, client):
        """A too-short query is a 422 with a readable message."""
        r = client.get(f"{API}/courses", params={"query": "hs"})
        assert r.status_code == 422 and "at least 3" in r.json()["detail"]

    def test_assignments_and_students(self, client):
        """The assignment and student pickers search within the course."""
        a = client.get(f"{API}/courses/{COURSE_ID}/assignments", params={"query": "paper"}).json()
        assert a["match"]["id"] == ASSIGNMENT_ID
        s = client.get(f"{API}/courses/{COURSE_ID}/students", params={"query": "bbrown"}).json()
        assert s["match"]["id"] == 2

    def test_canvas_error_is_502_with_reason(self, client, fake):
        """A Canvas failure becomes a 502 carrying Canvas's reason, not a bare 500."""
        fake.fail_paths[f"/api/v1/courses/{COURSE_ID}/assignments"] = 403
        r = client.get(f"{API}/courses/{COURSE_ID}/assignments")
        assert r.status_code == 502
        assert "403" in r.json()["detail"] and "not authorized" in r.json()["detail"]

    def test_unknown_course_is_404(self, client, fake):
        """A course Canvas says doesn't exist is a 404."""
        fake.fail_paths[f"/api/v1/courses/{COURSE_ID}/assignments"] = 404
        assert client.get(f"{API}/courses/{COURSE_ID}/assignments").status_code == 404


class TestPreview:
    def test_preview_groups_students(self, client, fake):
        """The preview splits students into who gets a blank, who submitted and who is omitted."""
        fake.submit(1)
        body = client.post(f"{API}/preview", json={"course_id": COURSE_ID, "assignment_id": ASSIGNMENT_ID,
                                                   "omit_ids": [3]}).json()
        assert [s["id"] for s in body["targets"]] == [2]
        assert [s["id"] for s in body["already_submitted"]] == [1]
        assert [s["id"] for s in body["omitted"]] == [3]
        assert fake.submitted_for == []  # previewing never writes

    def test_preview_of_unuploadable_assignment_is_422(self, client, fake):
        """An assignment that can't take a PDF is a 422 with the reason."""
        fake.assignment["submission_types"] = ["discussion_topic"]
        r = client.post(f"{API}/preview", json={"course_id": COURSE_ID, "assignment_id": ASSIGNMENT_ID})
        assert r.status_code == 422 and "file uploads" in r.json()["detail"]

    def test_preview_validates_ids(self, client):
        """Missing or non-positive ids are rejected by validation."""
        assert client.post(f"{API}/preview", json={"course_id": 0, "assignment_id": 1}).status_code == 422


class TestUploadJob:
    def test_upload_requires_previewed_students(self, client):
        """Starting an upload without any previewed student ids is a 422."""
        assert client.post(API, json=_upload_body(student_ids=())).status_code == 422

    def test_full_run_rows_snapshot_and_download(self, client, fake, registry):
        """An upload runs, the snapshot collapses rows to a count, and rows/xlsx come back."""
        job_id = client.post(API, json=_upload_body()).json()["job_id"]
        wait_for_job(registry, job_id)
        assert sorted(fake.submitted_for) == [1, 2, 3]

        snap = client.get(f"{API}/{job_id}").json()
        assert snap["status"] == "succeeded"
        assert snap["result"]["row_count"] == 3 and "rows" not in snap["result"]

        rows = client.get(f"{API}/{job_id}/rows").json()
        assert {r["status"] for r in rows} == {"uploaded"}

        dl = client.get(f"{API}/{job_id}/download")
        assert dl.status_code == 200
        assert f"upload_blanks_{job_id[:8]}.xlsx" in dl.headers["content-disposition"]
        sheet = openpyxl.load_workbook(io.BytesIO(dl.content))["Upload Results"]
        assert [c.value for c in sheet[1]][:2] == ["Canvas User ID", "Student"]
        assert sheet.max_row == 4

    def test_stream_ends_with_result(self, client, registry):
        """The SSE stream is data: lines ending in a result event."""
        job_id = client.post(API, json=_upload_body(student_ids=[1])).json()["job_id"]
        wait_for_job(registry, job_id)
        lines = [line for line in client.get(f"{API}/{job_id}/stream").text.splitlines() if line]
        events = [json.loads(line.removeprefix("data: ")) for line in lines]
        assert events[0]["type"] == "start" and events[-1]["type"] == "result"
        assert events[-1]["data"]["result"]["stats"]["counts"]["uploaded"] == 1

    def test_rows_before_completion_is_409_and_cancel_works(self, client, registry, monkeypatch):
        """A running job's rows are a 409, and DELETE cancels it."""
        async def _hang(job, request_data, *, canvas):
            """A pipeline that never finishes."""
            await asyncio.sleep(10)
        monkeypatch.setattr("tools.upload_blanks.routes.run_upload_blanks", _hang)
        job_id = client.post(API, json=_upload_body()).json()["job_id"]
        assert client.get(f"{API}/{job_id}/rows").status_code == 409
        assert client.delete(f"{API}/{job_id}").status_code == 200
        wait_for_job(registry, job_id)
        assert client.get(f"{API}/{job_id}").json()["status"] == "cancelled"

    def test_unknown_job_is_404(self, client):
        """Unknown job ids are 404 on every job endpoint."""
        for path in ("", "/rows", "/download", "/stream"):
            assert client.get(f"{API}/no-such-job{path}").status_code == 404
        assert client.delete(f"{API}/no-such-job").status_code == 404
