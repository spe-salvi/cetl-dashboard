"""Tests for the readygo_feed router — endpoint contracts, not segment logic."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.readygo_feed.routes import _write_segment_csv, segment_filename
from tools.readygo_feed.service import READYGO_COLUMNS


@pytest.fixture
def registry():
    """A fresh job registry per test."""
    return JobRegistry()


def _row(sis_id: str) -> dict:
    """One ReadyGo row with only sisCourseIds filled, as segment_rows builds it."""
    return {
        "sisCourseIds": sis_id,
        "lmsCourseIds": "",
        "lmsUserIds": "",
        "sisUserIds": "",
        "customStartDate": "",
        "customEndDate": "",
    }


def _stub_segments():
    """Two canned segments: one with a row, one empty."""
    return [
        {"label": "grad_ol_one", "count": 1, "rows": [_row("THE-501-OL-1A")]},
        {"label": "grad_ol_two", "count": 0, "rows": []},
    ]


@pytest.fixture
def captured():
    """Collects the request_data each stubbed run receives."""
    return []


@pytest.fixture
def stub_work(monkeypatch, captured):
    """Replace the orchestration with a quick stub that returns canned segments."""

    async def _stub(job, request_data, *, canvas):
        """Fake run: one start event, then the canned result."""
        captured.append(request_data)
        job.emit("start", message="Fetching courses...")
        await asyncio.sleep(0)
        return {
            "segments": _stub_segments(),
            "stats": {
                "term_id": request_data.get("term_id"),
                "term_name": "Summer 2027",
                "total_courses": 1,
            },
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.readygo_feed.routes.run_readygo_feed", _stub)
    return _stub


@pytest.fixture
def changes_work(monkeypatch):
    """A stub run that was compared with an earlier run of its term."""

    async def _stub(job, request_data, *, canvas):
        """Fake run whose first segment gained one course and lost one."""
        segments = _stub_segments()
        segments[0]["changes"] = {
            "rows": [
                {"change": "added", "sisCourseIds": "THE-501-OL-1A", "courseCode": "THE-501-OL-1A", "canvasCourseId": 7},
                {"change": "removed", "sisCourseIds": "THE-499-OL-1A", "courseCode": "THE-499-OL-1A", "canvasCourseId": 6},
            ],
            "added": 1,
            "removed": 1,
        }
        segments[1]["changes"] = {"rows": [], "added": 0, "removed": 0}
        return {
            "segments": segments,
            "stats": {
                "term_id": 101,
                "term_name": "Fall 2026",
                "total_courses": 1,
                "compared_with": {"run_at": "2026-12-01T15:00:00+00:00", "job_id": "earlier"},
            },
            "metrics": {},
        }

    monkeypatch.setattr("tools.readygo_feed.routes.run_readygo_feed", _stub)
    return _stub


@pytest.fixture
def hang_work(monkeypatch):
    """Replace the orchestration with one that never finishes on its own."""

    async def hang(job, request_data, *, canvas):
        """Fake run that sleeps until cancelled."""
        await asyncio.sleep(10)
        return {"segments": [], "stats": {}, "metrics": {}}

    monkeypatch.setattr("tools.readygo_feed.routes.run_readygo_feed", hang)
    return hang


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas client injected."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _start(client, registry, body=None):
    """POST a run, wait for it to finish, and return its job id."""
    job_id = client.post("/api/readygo_feed", json=body or {"term_id": 101}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestPostValidation:
    def test_valid_request_accepted(self, client, stub_work):
        """A request with just a term is accepted with 202."""
        response = client.post("/api/readygo_feed", json={"term_id": 101})
        assert response.status_code == 202
        assert response.json()["job_id"]

    def test_semester_type_is_no_longer_a_request_field(self, client, stub_work, registry, captured):
        """A semester_type from an old client is accepted but dropped; the term decides it."""
        response = client.post(
            "/api/readygo_feed", json={"term_id": 101, "semester_type": "winter"}
        )
        assert response.status_code == 202
        wait_for_job(registry, response.json()["job_id"])
        assert "semester_type" not in captured[0]

    def test_non_numeric_term_returns_422(self, client, stub_work):
        """A term_id that isn't a number is rejected with a list-shaped detail."""
        response = client.post("/api/readygo_feed", json={"term_id": "fall"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_no_term_id_accepted_by_schema(self, client, stub_work):
        """A missing term_id is left for the orchestration's default-term fallback."""
        response = client.post("/api/readygo_feed", json={})
        assert response.status_code == 202

    def test_request_fields_forwarded_with_defaults(self, client, stub_work, registry, captured):
        """The orchestration receives the body with unset fields filled as None; a stray env is dropped."""
        _start(client, registry, {"term_id": 101, "search_term": "-OL-", "env": "beta"})
        assert captured == [{
            "account_id": None,
            "term_id": 101,
            "search_term": "-OL-",
        }]


class TestConfig:
    def test_reports_env_defaults(self, client, monkeypatch):
        """The config endpoint echoes the READYGO_* defaults for the form."""
        monkeypatch.setenv("READYGO_DEFAULT_TERM", "121")
        monkeypatch.setenv("READYGO_SEARCH_TERM", "-HY-")
        body = client.get("/api/readygo_feed/config").json()
        assert body == {"default_term": 121, "default_search_term": "-HY-"}


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """An unknown job id is a 404."""
        response = client.get("/api/readygo_feed/no-such-id")
        assert response.status_code == 404

    def test_result_collapses_segments_to_summaries(self, client, stub_work, registry):
        """The job snapshot lists segment counts but never the row data."""
        job_id = _start(client, registry)

        response = client.get(f"/api/readygo_feed/{job_id}")
        result = response.json()["result"]
        assert result["segments"] == [
            {"label": "grad_ol_one", "count": 1, "added": None, "removed": None},
            {"label": "grad_ol_two", "count": 0, "added": None, "removed": None},
        ]
        assert "rows" not in result["segments"][0]
        assert result["stats"]["term_id"] == 101

    def test_failed_job_reports_error(self, client, registry, monkeypatch):
        """A job whose orchestration raised shows status failed and the error text."""

        async def boom(job, request_data, *, canvas):
            """Fake run that fails immediately."""
            raise ValueError("term_id is required")

        monkeypatch.setattr("tools.readygo_feed.routes.run_readygo_feed", boom)
        job_id = _start(client, registry, {})
        body = client.get(f"/api/readygo_feed/{job_id}").json()
        assert body["status"] == "failed"
        assert "term_id" in body["error"]
        assert body["result"] is None


class TestListSegments:
    def test_completed_lists_segment_summaries(self, client, stub_work, registry):
        """A finished job lists each segment's label and count."""
        job_id = _start(client, registry)

        response = client.get(f"/api/readygo_feed/{job_id}/segments")
        assert response.status_code == 200
        assert response.json() == [
            {"label": "grad_ol_one", "count": 1, "added": None, "removed": None},
            {"label": "grad_ol_two", "count": 0, "added": None, "removed": None},
        ]

    def test_incomplete_returns_409(self, client, registry, hang_work):
        """Segments of a still-running job are a 409."""
        job_id = client.post("/api/readygo_feed", json={"term_id": 101}).json()["job_id"]
        try:
            response = client.get(f"/api/readygo_feed/{job_id}/segments")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_job_returns_404(self, client, stub_work):
        """Segments of an unknown job are a 404."""
        response = client.get("/api/readygo_feed/no-such-id/segments")
        assert response.status_code == 404


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling an unknown job is a 404."""
        response = client.delete("/api/readygo_feed/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = _start(client, registry)
        response = client.delete(f"/api/readygo_feed/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, hang_work):
        """Cancelling a running job returns 200 and the job ends cancelled."""
        job_id = client.post("/api/readygo_feed", json={"term_id": 101}).json()["job_id"]
        response = client.delete(f"/api/readygo_feed/{job_id}")
        assert response.status_code == 200
        wait_for_job(registry, job_id)
        assert registry.get(job_id).status == JobStatus.CANCELLED


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The stream emits start first and ends with a result event carrying the result."""
        job_id = client.post("/api/readygo_feed", json={"term_id": 101}).json()["job_id"]

        with client.stream("GET", f"/api/readygo_feed/{job_id}/stream") as r:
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
        # The frontend hook reads data.result (not data.value).
        assert events[-1]["data"]["result"]["stats"]["term_id"] == 101

    def test_unknown_job_returns_404(self, client, stub_work):
        """Streaming an unknown job is a 404."""
        response = client.get("/api/readygo_feed/no-such-id/stream")
        assert response.status_code == 404


def _finished_job(stats, *, created=datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)):
    """A stand-in finished job carrying `stats`, started at `created`."""
    return SimpleNamespace(result={"stats": stats}, created_at=created)


class TestSegmentFilename:
    def test_term_name_label_and_run_date(self):
        """The name carries the slugged term name, the segment and the run date."""
        job = _finished_job({"term_id": 120, "term_name": "Fall 2026"})
        run_date = job.created_at.astimezone().strftime("%Y-%m-%d")
        assert segment_filename(job, "ol_long") == f"readygo_fall-2026_ol_long_{run_date}.csv"

    def test_different_terms_get_different_names(self):
        """A fall run and a summer run no longer produce look-alike files."""
        fall = segment_filename(_finished_job({"term_name": "Fall 2026"}), "grad_ol_one")
        summer = segment_filename(_finished_job({"term_name": "Summer 2027"}), "grad_ol_one")
        assert "fall-2026" in fall and "summer-2027" in summer

    def test_odd_characters_are_slugged(self):
        """Quotes, slashes and spaces in a term name can't break the header."""
        job = _finished_job({"term_name": ' 2026/27 "Winter" Intersession '})
        assert segment_filename(job, "ol_long").startswith("readygo_2026-27-winter-intersession_ol_long_")

    def test_unnamed_term_falls_back_to_id(self):
        """A run whose term had no name uses term-<id>."""
        job = _finished_job({"term_id": 120, "term_name": None})
        assert segment_filename(job, "ol_long").startswith("readygo_term-120_ol_long_")


class TestSegmentDownload:
    def test_completed_segment_returns_csv(self, client, stub_work, registry):
        """A segment downloads as a BOM-prefixed CSV attachment with the ReadyGo header."""
        job_id = _start(client, registry)

        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/download")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        cd = response.headers.get("content-disposition", "")
        run_date = registry.get(job_id).created_at.astimezone().strftime("%Y-%m-%d")
        assert cd == f'attachment; filename="readygo_summer-2027_grad_ol_one_{run_date}.csv"'

        # utf-8-sig: content starts with the BOM.
        assert response.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows[0] == READYGO_COLUMNS
        assert rows[1] == ["THE-501-OL-1A", "", "", "", "", ""]
        assert len(rows) == 2

    def test_empty_segment_returns_header_only_csv(self, client, stub_work, registry):
        """An empty segment still downloads, with just the header row."""
        job_id = _start(client, registry)

        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_two/download")
        assert response.status_code == 200
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows == [READYGO_COLUMNS]

    def test_unicode_comma_and_quote_values_round_trip(self, client, registry, monkeypatch):
        """SIS ids with accents, commas, quotes and newlines survive the download intact."""
        odd = ['ÉTU-501-OL-1A', 'A,B-501', 'Say "hi"-501', 'line\nbreak', '中文-501']

        async def odd_run(job, request_data, *, canvas):
            """Fake run whose one segment has awkward SIS ids."""
            return {
                "segments": [{"label": "grad_ol_one", "count": len(odd), "rows": [_row(s) for s in odd]}],
                "stats": {}, "metrics": {},
            }

        monkeypatch.setattr("tools.readygo_feed.routes.run_readygo_feed", odd_run)
        job_id = _start(client, registry)
        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/download")
        text = response.content.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text, newline="")))
        assert [r["sisCourseIds"] for r in rows] == odd

    def test_unknown_label_returns_404(self, client, stub_work, registry):
        """A label not on this job is a 404."""
        job_id = _start(client, registry)

        response = client.get(f"/api/readygo_feed/{job_id}/segments/no-such-label/download")
        assert response.status_code == 404

    def test_incomplete_job_returns_409(self, client, registry, hang_work):
        """Downloading from a still-running job is a 409."""
        job_id = client.post("/api/readygo_feed", json={"term_id": 101}).json()["job_id"]
        try:
            response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/download")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_unknown_job_returns_404(self, client, stub_work):
        """Downloading from an unknown job is a 404."""
        response = client.get("/api/readygo_feed/no-such-id/segments/grad_ol_one/download")
        assert response.status_code == 404


class TestWriteSegmentCsv:
    def test_uses_crlf_line_endings(self):
        """Rows end in CRLF, the csv module default that Excel and ReadyGo expect."""
        raw = _write_segment_csv([_row("X-501")]).getvalue()
        assert raw == "﻿sisCourseIds,lmsCourseIds,lmsUserIds,sisUserIds,customStartDate,customEndDate\r\nX-501,,,,,\r\n".encode("utf-8")

    def test_quotes_values_with_commas_and_quotes(self):
        """Commas and double quotes are escaped per RFC 4180."""
        raw = _write_segment_csv([_row('A,"B"')]).getvalue().decode("utf-8-sig")
        assert raw.splitlines()[1] == '"A,""B""",,,,,'


class TestChangesDownload:
    def test_summaries_carry_change_counts(self, client, changes_work, registry):
        """A compared run lists how many courses each segment gained and lost."""
        job_id = _start(client, registry)
        assert client.get(f"/api/readygo_feed/{job_id}/segments").json() == [
            {"label": "grad_ol_one", "count": 1, "added": 1, "removed": 1},
            {"label": "grad_ol_two", "count": 0, "added": 0, "removed": 0},
        ]

    def test_changes_csv_lists_added_and_removed(self, client, changes_work, registry):
        """The changes file is a BOM-prefixed CSV of added and removed courses, named after the term."""
        job_id = _start(client, registry)
        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/changes")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        run_date = registry.get(job_id).created_at.astimezone().strftime("%Y-%m-%d")
        assert response.headers["content-disposition"] == (
            f'attachment; filename="readygo_fall-2026_grad_ol_one_changes_{run_date}.csv"'
        )
        assert response.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows == [
            ["change", "sisCourseIds", "courseCode", "canvasCourseId"],
            ["added", "THE-501-OL-1A", "THE-501-OL-1A", "7"],
            ["removed", "THE-499-OL-1A", "THE-499-OL-1A", "6"],
        ]

    def test_unchanged_segment_has_header_only(self, client, changes_work, registry):
        """A segment with no changes still downloads, with just the header."""
        job_id = _start(client, registry)
        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_two/changes")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows == [["change", "sisCourseIds", "courseCode", "canvasCourseId"]]

    def test_first_run_of_term_has_no_changes_file(self, client, stub_work, registry):
        """With nothing to compare with, the changes file is a 404 with a reason."""
        job_id = _start(client, registry)
        response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/changes")
        assert response.status_code == 404
        assert "earlier run" in response.json()["detail"]

    def test_unknown_label_is_404(self, client, changes_work, registry):
        """A label the job doesn't have is a 404."""
        job_id = _start(client, registry)
        response = client.get(f"/api/readygo_feed/{job_id}/segments/nope/changes")
        assert response.status_code == 404

    def test_running_job_is_409(self, client, registry, hang_work):
        """Changes of a still-running job are a 409."""
        job_id = client.post("/api/readygo_feed", json={"term_id": 101}).json()["job_id"]
        try:
            response = client.get(f"/api/readygo_feed/{job_id}/segments/grad_ol_one/changes")
            assert response.status_code == 409
        finally:
            registry.get(job_id).cancel()

    def test_changes_filename_suffix(self):
        """segment_filename puts the suffix between the label and the date."""
        job = _finished_job({"term_name": "Fall 2026"})
        run_date = job.created_at.astimezone().strftime("%Y-%m-%d")
        assert segment_filename(job, "ol_long", suffix="changes") == f"readygo_fall-2026_ol_long_changes_{run_date}.csv"
