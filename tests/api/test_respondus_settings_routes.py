"""Tests for the respondus_settings router — endpoint contracts, not audit logic."""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace

import openpyxl

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas, get_job_registry
from api.main import app
from tests.api.conftest import wait_for_job
from elearning_shared.jobs import JobRegistry


LIVE_URL = "https://school.instructure.com"


@pytest.fixture(autouse=True)
def no_instance_env(monkeypatch):
    """Beta/Test come only from the live URL unless a test sets their variables."""
    for name in ("CANVAS_BASE_URL_BETA", "CANVAS_BASE_URL_TEST", "CANVAS_TOKEN_BETA", "CANVAS_TOKEN_TEST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CANVAS_TOKEN", "live-token")


@pytest.fixture
def registry():
    """A fresh job registry for each test."""
    return JobRegistry()


@pytest.fixture
def stub_work(monkeypatch):
    """Replace the real audit with a quick stub that returns one row per sheet."""
    async def _stub(job, request_data, *, canvas):
        """Stand-in audit: emits start/progress and returns a fixed one-course result."""
        job.emit("start", message="Fetching courses...")
        await asyncio.sleep(0)
        job.emit("progress", completed=1, total=1, pct=100, desc="stubbed")
        return {
            "errors": [{"sis_course_id": "S1", "course_name": "A",
                        "errors": ["Tab not enabled", "Module not published"]}],
            "items": [{"sis_course_id": "S1", "item_name": "X", "in_mod": False,
                       "mod_pub": False, "item_pub": False, "exists": False, "item_type": ""}],
            "summary": [{
                "sis_course_id": "S1", "course_name": "A", "any_present": False,
                "tab_enabled": False, "has_page": False, "has_file": False,
                "has_link": False, "has_classic_quiz": False, "has_new_quiz": False,
            }],
            "stats": {"total_courses": 1, "courses_with_errors": 1, "api_errors": 0},
            "metrics": {"elapsed_seconds": 0.01},
        }

    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", _stub)
    return _stub


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas client injected; kept open so jobs keep running."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: SimpleNamespace(base_url=LIVE_URL, http_client=None)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def hanging_job(client, registry, monkeypatch):
    """Start a job whose work never finishes, yield its id, and cancel it afterwards."""
    async def hang(job, request_data, *, canvas):
        """Stand-in audit that sleeps long enough to stay RUNNING for the whole test."""
        await asyncio.sleep(10)
        return {}

    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", hang)
    job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
    yield job_id
    registry.get(job_id).cancel()


class TestPostValidation:
    def test_missing_term_ids_returns_422(self, client, stub_work):
        """A body without term_ids is rejected."""
        response = client.post("/api/respondus_settings", json={})
        assert response.status_code == 422

    def test_empty_term_ids_returns_422(self, client, stub_work):
        """An empty term list is rejected so nobody runs an accidental all-terms audit."""
        response = client.post("/api/respondus_settings", json={"term_ids": []})
        assert response.status_code == 422

    def test_valid_term_ids_accepted(self, client, stub_work):
        """A body with one term id starts a job (202)."""
        response = client.post("/api/respondus_settings", json={"term_ids": [100]})
        assert response.status_code == 202

    def test_non_integer_term_id_returns_422(self, client, stub_work):
        """A term id that isn't a whole number is rejected with a pydantic error list."""
        response = client.post("/api/respondus_settings", json={"term_ids": ["abc"]})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_request_reaches_pipeline_with_defaults(self, client, registry, monkeypatch):
        """The validated body (with the default delivery filled in) is what the pipeline receives."""
        seen = {}

        async def capture(job, request_data, *, canvas):
            """Stand-in audit that records the request it was given."""
            seen.update(request_data)
            return {}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", capture)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [117, 118]}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert seen == {"term_ids": [117, 118], "delivery": "online", "instance": "live"}

    @pytest.mark.parametrize("delivery", ["online", "on_ground", "all"])
    def test_each_delivery_mode_accepted(self, client, stub_work, delivery):
        """Each of the three delivery modes starts a job."""
        response = client.post(
            "/api/respondus_settings", json={"term_ids": [100], "delivery": delivery},
        )
        assert response.status_code == 202

    def test_unknown_delivery_returns_422(self, client, stub_work):
        """A delivery mode other than online/on_ground/all is rejected."""
        response = client.post(
            "/api/respondus_settings", json={"term_ids": [100], "delivery": "hybrid"},
        )
        assert response.status_code == 422


class TestGetJob:
    def test_unknown_returns_404(self, client, stub_work):
        """Status for a job id that was never created is a 404."""
        response = client.get("/api/respondus_settings/no-such-id")
        assert response.status_code == 404

    def test_sheets_collapsed_to_counts(self, client, stub_work, registry):
        """The status snapshot replaces the three sheets with counts but keeps stats."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}")
        result = response.json()["result"]
        assert "errors" not in result
        assert "items" not in result
        assert "summary" not in result
        assert result["errors_count"] == 1
        assert result["items_count"] == 1
        assert result["summary_count"] == 1
        assert result["stats"]["total_courses"] == 1


class TestGetRows:
    def test_returns_summary_rows(self, client, stub_work, registry):
        """Completed rows endpoint returns the summary sheet."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/rows")
        assert response.status_code == 200
        assert response.json()[0]["sis_course_id"] == "S1"

    def test_incomplete_returns_409(self, client, hanging_job):
        """Asking for rows while the job is still running is a 409, not empty data."""
        response = client.get(f"/api/respondus_settings/{hanging_job}/rows")
        assert response.status_code == 409

    def test_unknown_returns_404(self, client, stub_work):
        """Rows for a job id that was never created is a 404."""
        response = client.get("/api/respondus_settings/no-such-id/rows")
        assert response.status_code == 404

    def test_empty_summary_returns_empty_list(self, client, registry, monkeypatch):
        """A run that matched no courses returns [] rather than an error."""
        async def empty_stub(job, request_data, *, canvas):
            """Stand-in audit that finds no courses."""
            return {"errors": [], "items": [], "summary": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", empty_stub)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/rows")
        assert response.status_code == 200
        assert response.json() == []

    def test_rows_match_summary_schema(self, client, stub_work, registry):
        """Each row carries exactly the Course Summary fields."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)

        row = client.get(f"/api/respondus_settings/{job_id}/rows").json()[0]
        assert set(row) == {
            "sis_course_id", "course_name", "any_present", "tab_enabled", "has_page",
            "has_file", "has_link", "has_classic_quiz", "has_new_quiz",
        }


class TestDelete:
    def test_unknown_returns_404(self, client, stub_work):
        """Cancelling a job id that was never created is a 404."""
        response = client.delete("/api/respondus_settings/no-such-id")
        assert response.status_code == 404

    def test_completed_returns_409(self, client, stub_work, registry):
        """A finished job can't be cancelled."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.delete(f"/api/respondus_settings/{job_id}")
        assert response.status_code == 409

    def test_running_job_is_cancelled(self, client, registry, hanging_job):
        """DELETE on a running job returns 200 and the job ends CANCELLED."""
        response = client.delete(f"/api/respondus_settings/{hanging_job}")
        assert response.status_code == 200
        wait_for_job(registry, hanging_job)
        assert registry.get(hanging_job).status.value == "cancelled"


class TestSSEStream:
    def test_stream_yields_events(self, client, stub_work):
        """The SSE stream delivers start through result as `data:` frames."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]

        with client.stream("GET", f"/api/respondus_settings/{job_id}/stream") as r:
            assert r.status_code == 200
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


class TestDownload:
    def test_completed_returns_xlsx(self, client, stub_work, registry):
        """A completed job downloads as an xlsx attachment."""
        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert ".xlsx" in cd

    def test_download_with_empty_sheets(self, client, registry, monkeypatch):
        """A run with no rows still downloads a valid workbook with header-only sheets."""
        async def empty_stub(job, request_data, *, canvas):
            """Stand-in audit that finds no courses."""
            return {"errors": [], "items": [], "summary": [],
                    "stats": {"total_courses": 0, "courses_with_errors": 0, "api_errors": 0},
                    "metrics": {}}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", empty_stub)

        job_id = client.post(
            "/api/respondus_settings", json={"term_ids": [100]},
        ).json()["job_id"]
        wait_for_job(registry, job_id)

        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"

        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        assert wb.sheetnames == ["Errors", "Items", "Course Summary"]
        assert [c.value for c in wb["Errors"][1]] == ["SIS Course ID", "Course Name", "Error(s)"]
        assert wb["Errors"].max_row == 1
        assert wb["Course Summary"].max_row == 1

    def test_content_type_is_xlsx(self, client, stub_work, registry):
        """The download is served with the spreadsheet media type and a job-specific filename."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        response = client.get(f"/api/respondus_settings/{job_id}/download")
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert f"respondus_settings_{job_id[:8]}.xlsx" in response.headers["content-disposition"]

    def test_workbook_has_three_sheets_with_expected_rows(self, client, stub_work, registry):
        """The Errors, Items and Course Summary sheets hold the job's rows under the reference headers."""
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        wb = openpyxl.load_workbook(
            io.BytesIO(client.get(f"/api/respondus_settings/{job_id}/download").content)
        )

        assert wb.sheetnames == ["Errors", "Items", "Course Summary"]
        errors = list(wb["Errors"].iter_rows(values_only=True))
        assert errors[0] == ("SIS Course ID", "Course Name", "Error(s)")
        assert errors[1] == ("S1", "A", "Tab not enabled; Module not published")

        items = list(wb["Items"].iter_rows(values_only=True))
        assert items[0] == (
            "SIS Course ID", "Item Name", "In Modules", "Module Published",
            "Item Published", "Item Exists", "Item Type",
        )
        assert items[1][:2] == ("S1", "X")

        summary = list(wb["Course Summary"].iter_rows(values_only=True))
        assert summary[0] == (
            "SIS Course ID", "Course Name", "Any Respondus Items Present", "Tab Enabled",
            "Has Page", "Has File/Guide", "Has Link", "Has Classic Quiz", "Has New Quiz",
        )
        assert summary[1][0] == "S1"
        assert summary[1][3] is False

    def test_unknown_returns_404(self, client, stub_work):
        """Downloading a job id that was never created is a 404."""
        assert client.get("/api/respondus_settings/no-such-id/download").status_code == 404

    def test_incomplete_returns_409(self, client, hanging_job):
        """Downloading before the job finishes is a 409."""
        assert client.get(f"/api/respondus_settings/{hanging_job}/download").status_code == 409

    def test_failed_job_returns_409(self, client, registry, monkeypatch):
        """A job whose pipeline raised has no report to download."""
        async def boom(job, request_data, *, canvas):
            """Stand-in audit that fails outright."""
            raise RuntimeError("listing failed")

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", boom)
        job_id = client.post("/api/respondus_settings", json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert client.get(f"/api/respondus_settings/{job_id}/download").status_code == 409


# ---------------------------------------------------------------------------
# The update: Prepare (/plan) and Apply (/apply)
# ---------------------------------------------------------------------------

API = "/api/respondus_settings"
PLAN = {
    "terms": [121], "delivery": "online",
    "source": {"course_id": 1411, "name": "E-Learning File Sharing", "url": "u", "module": "m", "missing": []},
    "courses": [
        {"course_id": 50, "sis_course_id": "A", "course_name": "A", "actions": [{"kind": "enable_tab"}], "error": None},
        {"course_id": 51, "sis_course_id": "B", "course_name": "B", "actions": [{"kind": "add_link"}], "error": None},
        {"course_id": 52, "sis_course_id": "C", "course_name": "C", "actions": [], "error": None},
    ],
    "stats": {"courses": 3}, "metrics": {},
}
OUTCOME = {"source": PLAN["source"], "courses": [], "stats": {"steps": 0}, "metrics": {}}


@pytest.fixture
def stub_update(monkeypatch):
    """Replace Prepare and Apply with stubs; records what each was given."""
    calls = {"plan": [], "apply": [], "canvases": []}

    async def plan(job, request_data, *, canvas):
        """Stand-in Prepare."""
        calls["plan"].append(request_data)
        calls["canvases"].append(canvas.base_url)
        return {**PLAN, "courses": [dict(c) for c in PLAN["courses"]]}

    async def apply(job, plan_result, course_ids, *, canvas):
        """Stand-in Apply."""
        calls["apply"].append(course_ids)
        calls["canvases"].append(canvas.base_url)
        return OUTCOME

    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_plan", plan)
    monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_apply", apply)
    return calls


def prepared(client, registry, body=None):
    """Start a stubbed Prepare and wait for it; returns its job id."""
    job_id = client.post(f"{API}/plan", json=body or {"term_ids": [121]}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestUpdate:
    def test_plan_takes_the_audit_body(self, client, registry, stub_update):
        """Prepare takes terms and delivery like an audit, and needs a term."""
        prepared(client, registry)
        assert stub_update["plan"] == [{"term_ids": [121], "delivery": "online", "instance": "live"}]
        assert client.post(f"{API}/plan", json={"term_ids": []}).status_code == 422

    def test_get_plan(self, client, registry, stub_update):
        """The plan is served without metrics; it isn't an outcome or an audit."""
        plan_id = prepared(client, registry)
        body = client.get(f"{API}/{plan_id}/plan").json()
        assert body["source"]["course_id"] == 1411 and "metrics" not in body and "kind" not in body
        assert client.get(f"{API}/{plan_id}/outcome").status_code == 409
        assert client.get(f"{API}/{plan_id}/rows").status_code == 409
        assert client.get(f"{API}/{plan_id}/download").status_code == 409

    def test_status_collapses_the_course_list(self, client, registry, stub_update):
        """GET /{id} reports a plan's courses as a count."""
        plan_id = prepared(client, registry)
        result = client.get(f"{API}/{plan_id}").json()["result"]
        assert result["courses_count"] == 3 and "courses" not in result

    def test_apply_courses_with_changes_minus_skipped(self, client, registry, stub_update):
        """Apply gets the plan's courses with changes, minus those left out."""
        plan_id = prepared(client, registry)
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id, "skip": [51]})
        assert response.status_code == 202
        wait_for_job(registry, response.json()["job_id"])
        assert stub_update["apply"] == [[50]]
        outcome = client.get(f"{API}/{response.json()['job_id']}/outcome").json()
        assert outcome["stats"] == {"steps": 0} and "kind" not in outcome

    def test_apply_once(self, client, registry, stub_update):
        """A plan can't be applied twice."""
        plan_id = prepared(client, registry)
        assert client.post(f"{API}/apply", json={"plan_job_id": plan_id}).status_code == 202
        second = client.post(f"{API}/apply", json={"plan_job_id": plan_id})
        assert second.status_code == 409 and "already applied" in second.json()["detail"]

    def test_apply_rejects_a_stale_plan(self, client, registry, stub_update):
        """A plan over an hour old must be prepared again."""
        from datetime import datetime, timedelta, timezone
        plan_id = prepared(client, registry)
        registry.get(plan_id).finished_at = datetime.now(timezone.utc) - timedelta(hours=2)
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id})
        assert response.status_code == 409 and "over an hour old" in response.json()["detail"]

    def test_apply_rejects_unknown_skip_and_nothing_left(self, client, registry, stub_update):
        """Leaving out a course not in the plan, or every course, is a 422; nothing is applied."""
        plan_id = prepared(client, registry)
        assert client.post(f"{API}/apply", json={"plan_job_id": plan_id, "skip": [99]}).status_code == 422
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id, "skip": [50, 51]})
        assert response.status_code == 422 and response.json()["detail"] == "No course left to change."
        assert stub_update["apply"] == []

    def test_apply_needs_a_plan(self, client, registry, stub_work, stub_update):
        """Unknown jobs are 404; an audit job is not a plan."""
        assert client.post(f"{API}/apply", json={"plan_job_id": "nope"}).status_code == 404
        audit_id = client.post(API, json={"term_ids": [100]}).json()["job_id"]
        wait_for_job(registry, audit_id)
        response = client.post(f"{API}/apply", json={"plan_job_id": audit_id})
        assert response.status_code == 409
        assert client.get(f"{API}/{audit_id}/plan").status_code == 409


class TestInstances:
    def test_list(self, client):
        """Live is the dashboard's Canvas; Beta and Test follow Instructure's naming. No tokens are listed."""
        body = client.get(f"{API}/instances").json()
        assert [(i["key"], i["host"], i["configured"]) for i in body] == [
            ("live", "school.instructure.com", True),
            ("beta", "school.beta.instructure.com", True),
            ("test", "school.test.instructure.com", True),
        ]
        assert "token" not in json.dumps(body)

    def test_unknown_or_unconfigured_instance_is_422(self, client, stub_work):
        """Only live, beta and test, and only when configured."""
        assert client.post(API, json={"term_ids": [1], "instance": "prod"}).status_code == 422
        app.dependency_overrides[get_canvas] = lambda: SimpleNamespace(base_url="https://canvas.school.edu",
                                                                         http_client=None)
        response = client.post(API, json={"term_ids": [1], "instance": "beta"})
        assert response.status_code == 422 and "CANVAS_BASE_URL_BETA" in response.json()["detail"]

    def test_audit_on_beta(self, client, registry, monkeypatch):
        """The audit reads Beta, says so on the stream, and its result and report name carry the instance."""
        seen = []

        async def capture(job, request_data, *, canvas):
            """Stand-in audit that records the Canvas it was given."""
            seen.append(canvas.base_url)
            return {"errors": [], "items": [], "summary": [], "stats": {}, "metrics": {}}

        monkeypatch.setattr("tools.respondus_settings.routes.run_respondus_audit", capture)
        job_id = client.post(API, json={"term_ids": [1], "instance": "beta"}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert seen == ["https://school.beta.instructure.com"]
        assert "Running against Canvas Beta: school.beta.instructure.com" in client.get(f"{API}/{job_id}/stream").text
        assert client.get(f"{API}/{job_id}").json()["result"]["instance"] == {
            "key": "beta", "label": "Beta", "host": "school.beta.instructure.com"}
        assert "respondus_settings_beta_" in client.get(f"{API}/{job_id}/download").headers["content-disposition"]

    def test_apply_uses_the_plans_instance(self, client, registry, stub_update):
        """A plan prepared on Test is applied on Test."""
        plan_id = prepared(client, registry, {"term_ids": [121], "instance": "test"})
        assert client.get(f"{API}/{plan_id}/plan").json()["instance"]["key"] == "test"
        apply_id = client.post(f"{API}/apply", json={"plan_job_id": plan_id}).json()["job_id"]
        wait_for_job(registry, apply_id)
        assert stub_update["canvases"] == ["https://school.test.instructure.com"] * 2
        assert client.get(f"{API}/{apply_id}/outcome").json()["instance"]["key"] == "test"

    def test_apply_refuses_when_the_plans_instance_is_gone(self, client, registry, stub_update, monkeypatch):
        """If Beta stopped being configured after Prepare, Apply is refused rather than run on Live."""
        plan_id = prepared(client, registry, {"term_ids": [121], "instance": "beta"})
        monkeypatch.delenv("CANVAS_TOKEN")
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id})
        assert response.status_code == 422 and stub_update["apply"] == []
