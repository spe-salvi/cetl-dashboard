"""Tests for the catechism_assessment router: endpoint contracts, not review logic."""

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
from elearning_shared.jobs import JobRegistry
from tests.api.conftest import wait_for_job

API = "/api/catechism_assessment"

DATES = {
    "main": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
             "exam2": {"open": "2026-11-08", "close": "2026-11-14"}},
    "gaming": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-18"}},
}
BODY = {"term_id": 121, "dates": DATES}
LIVE_URL = "https://school.instructure.com"

EXAM = {
    "quiz_id": 1, "title": "THE-101 CCC Assessment Exam 1",
    "unlock_at": "2026-09-06T04:00:00Z", "due_at": "2026-09-13T03:59:59Z", "lock_at": "2026-09-13T03:59:59Z",
    "unlock_at_local": "Sun Sep 6, 2026 12:00 AM", "due_at_local": "Sat Sep 12, 2026 11:59 PM",
    "lock_at_local": "Sat Sep 12, 2026 11:59 PM", "time_limit": 25, "allowed_attempts": 1,
    "question_count": 50, "points_possible": 50.0, "published": True, "locked": True,
    "from_blueprint": False, "show_correct_answers": False, "hide_results": "always",
}
RESULT = {
    "term": {"id": 121, "name": "2026-2027 - Fall", "start_at": None, "end_at": None},
    "dates": DATES,
    "blueprints": [{
        "course_id": 10, "name": "Foundations Blueprint", "course_code": "BP-THE-101", "course_number": "101",
        "url": "https://canvas.test/courses/10", "last_sync_at": None, "last_sync_local": "",
        "unsynced_changes": 2, "sections_this_term": 1, "other_term_associations": 0,
        "exam1": EXAM, "exam2": None,
        "issues": ["2 unsynced changes: sync the blueprint", "Exam 2 not found"], "error": None,
    }],
    "sections": [{
        "course_id": 20, "name": "Foundations", "course_code": "THE-101-A", "sis_course_id": "202610-THE-101-A",
        "course_number": "101", "published": True, "url": "https://canvas.test/courses/20",
        "blueprint": "BP-THE-101", "blueprint_id": 10, "module_after": "Week 2",
        "exam1": {**EXAM, "from_blueprint": True}, "exam2": None,
        "issues": ["2 'Catechism Assessment Information' pages: keep one, delete 1"], "error": None,
    }],
    "stats": {"blueprints": 1, "blueprints_in_use": 1, "blueprints_with_issues": 1, "sections": 1,
              "sections_with_issues": 1, "sections_unassociated": 0, "failed": 0},
    "metrics": {},
}


class _Calls(list):
    """The requests a stub was given, with the base URL of the Canvas each used."""

    def __init__(self):
        """Start empty."""
        super().__init__()
        self.canvases = []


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
    """Replace the review with a stub that returns RESULT; ``.canvases`` lists the Canvas each run used."""
    calls = _Calls()
    canvases = calls.canvases

    async def _stub(job, request_data, *, canvas):
        """Stand-in review: emits start/progress and returns RESULT."""
        calls.append(request_data)
        canvases.append(canvas.base_url)
        job.emit("start", message="Finding...")
        await asyncio.sleep(0)
        job.emit("progress", completed=1, total=1, pct=100, desc="Checking sections")
        return RESULT

    monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_review", _stub)
    return calls


@pytest.fixture
def client(registry):
    """TestClient with the registry and a dummy Canvas injected, kept open so jobs run."""
    app.dependency_overrides[get_job_registry] = lambda: registry
    app.dependency_overrides[get_canvas] = lambda: SimpleNamespace(base_url=LIVE_URL, http_client=None)
    with TestClient(app) as c:
        yield c


def finished_job(client, registry):
    """Start a stubbed review and wait for it to finish; returns its id."""
    job_id = client.post(API, json=BODY).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestStart:
    @pytest.mark.parametrize("body", [
        {}, {"dates": DATES}, {**BODY, "term_id": 0}, {**BODY, "term_id": "abc"}, {**BODY, "term_id": -5},
    ])
    def test_bad_term_is_422(self, client, stub_work, body):
        """The term is required and must be a positive id."""
        assert client.post(API, json=body).status_code == 422

    @pytest.mark.parametrize("dates", [
        None,
        {"main": DATES["main"]},  # Gaming missing
        {**DATES, "gaming": {"exam1": DATES["gaming"]["exam1"]}},  # an exam missing
        {**DATES, "main": {**DATES["main"], "exam1": {"open": "2026-09-06"}}},  # a close missing
        {**DATES, "main": {**DATES["main"], "exam1": {"open": "2026-09-13", "close": "2026-09-12"}}},
        {**DATES, "main": {**DATES["main"], "exam2": {"open": "2026-09-10", "close": "2026-11-14"}}},
        {**DATES, "main": {**DATES["main"], "exam1": {"open": "Sept 6", "close": "2026-09-12"}}},
    ])
    def test_bad_dates_are_422(self, client, stub_work, dates):
        """All eight dates are required, each exam opens before it closes, and Exam 1 comes first."""
        body = {"term_id": 121} if dates is None else {"term_id": 121, "dates": dates}
        response = client.post(API, json=body)
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)

    def test_one_day_exam_is_allowed(self, client, registry, stub_work):
        """An exam may open and close on the same day."""
        same_day = {**DATES, "main": {**DATES["main"], "exam1": {"open": "2026-09-12", "close": "2026-09-12"}}}
        assert client.post(API, json={"term_id": 121, "dates": same_day}).status_code == 202

    def test_start_returns_job_and_passes_term_and_dates(self, client, registry, stub_work):
        """POST answers 202 with a job id and hands the term and ISO dates to the review."""
        response = client.post(API, json=BODY)
        assert response.status_code == 202
        wait_for_job(registry, response.json()["job_id"])
        assert stub_work == [{**BODY, "instance": "live"}]
        assert stub_work.canvases == [LIVE_URL]


class TestResults:
    def test_snapshot_collapses_tables(self, client, registry, stub_work):
        """GET /{id} gives counts, not the rows."""
        job_id = finished_job(client, registry)
        snap = client.get(f"{API}/{job_id}").json()
        assert snap["status"] == "succeeded"
        assert snap["result"]["blueprints_count"] == 1 and snap["result"]["sections_count"] == 1
        assert "blueprints" not in snap["result"]
        assert snap["result"]["stats"]["sections_with_issues"] == 1

    def test_rows(self, client, registry, stub_work):
        """GET /{id}/rows returns the term and both tables."""
        job_id = finished_job(client, registry)
        rows = client.get(f"{API}/{job_id}/rows").json()
        assert rows["term"]["name"] == "2026-2027 - Fall"
        assert rows["dates"] == DATES
        assert rows["sections"][0]["campus"] == "main"
        assert rows["blueprints"][0]["exam1"]["due_at_local"] == "Sat Sep 12, 2026 11:59 PM"
        assert rows["blueprints"][0]["exam2"] is None
        assert rows["sections"][0]["module_after"] == "Week 2"

    def test_stream_frames(self, client, registry, stub_work):
        """The SSE stream sends data: frames ending with the result."""
        job_id = client.post(API, json=BODY).json()["job_id"]
        with client.stream("GET", f"{API}/{job_id}/stream") as response:
            body = "".join(response.iter_text())
        frames = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        assert [f["type"] for f in frames][0] == "start"
        assert frames[-1]["type"] == "result"
        assert frames[-1]["data"]["result"]["stats"]["blueprints"] == 1

    def test_download(self, client, registry, stub_work):
        """The Excel report has a Blueprints and a Sections sheet."""
        job_id = finished_job(client, registry)
        response = client.get(f"{API}/{job_id}/download")
        assert response.status_code == 200
        assert "catechism_assessment_" in response.headers["content-disposition"]
        book = openpyxl.load_workbook(io.BytesIO(response.content))
        assert book.sheetnames == ["Blueprints", "Sections"]
        bp = [c.value for c in book["Blueprints"][2]]
        header = [c.value for c in book["Blueprints"][1]]
        assert bp[header.index("Exam 1 Due")] == "Sat Sep 12, 2026 11:59 PM"
        assert bp[header.index("Issues")] == "2 unsynced changes: sync the blueprint; Exam 2 not found"
        assert bp[header.index("Exam 2 Settings")] in ("", None)
        assert "25 min, 1 attempt(s)" in bp[header.index("Exam 1 Settings")]
        sec_header = [c.value for c in book["Sections"][1]]
        sec = [c.value for c in book["Sections"][2]]
        assert sec[sec_header.index("Blueprint")] == "BP-THE-101"
        assert sec[sec_header.index("Campus")] == "Main campus & online"

    def test_download_with_no_rows(self, client, registry, monkeypatch):
        """An empty review still downloads, with headers only."""
        async def empty(job, request_data, *, canvas):
            return {"term": RESULT["term"], "dates": DATES, "blueprints": [], "sections": [],
                    "stats": {}, "metrics": {}}
        monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_review", empty)
        job_id = finished_job(client, registry)
        book = openpyxl.load_workbook(io.BytesIO(client.get(f"{API}/{job_id}/download").content))
        assert book["Sections"].max_row == 1

    @pytest.mark.parametrize("suffix", ["", "/rows", "/download", "/stream"])
    def test_unknown_job_is_404(self, client, suffix):
        """Every job endpoint 404s for an unknown id."""
        assert client.get(f"{API}/nope{suffix}").status_code == 404


class TestRunningAndCancel:
    @pytest.fixture
    def hanging(self, client, registry, monkeypatch):
        """A job that stays running; cancelled afterwards."""
        async def hang(job, request_data, *, canvas):
            await asyncio.sleep(10)
        monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_review", hang)
        job_id = client.post(API, json=BODY).json()["job_id"]
        yield job_id
        registry.get(job_id).cancel()

    @pytest.mark.parametrize("suffix", ["/rows", "/download"])
    def test_unfinished_job_is_409(self, client, hanging, suffix):
        """Results aren't served before the review succeeds."""
        assert client.get(f"{API}/{hanging}{suffix}").status_code == 409

    def test_cancel(self, client, registry, hanging):
        """DELETE cancels a running review; a second DELETE is a 409."""
        assert client.delete(f"{API}/{hanging}").status_code == 200
        wait_for_job(registry, hanging)
        assert client.delete(f"{API}/{hanging}").status_code == 409

    def test_cancel_unknown_is_404(self, client):
        """Cancelling an unknown job is a 404."""
        assert client.delete(f"{API}/nope").status_code == 404

    def test_failed_review_reports_error(self, client, registry, monkeypatch):
        """An unknown term fails the job with a readable error."""
        from tools.catechism_assessment.service import TermNotFound

        async def fail(job, request_data, *, canvas):
            raise TermNotFound("Term 9 was not found in Canvas.")
        monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_review", fail)
        job_id = finished_job(client, registry)
        snap = client.get(f"{API}/{job_id}").json()
        assert snap["status"] == "failed"
        assert client.get(f"{API}/{job_id}/rows").status_code == 409


# ---------------------------------------------------------------------------
# The update: Prepare (/plan) and Apply (/apply)
# ---------------------------------------------------------------------------

PLAN = {
    "term": RESULT["term"], "dates": DATES, "courses": ["101"],
    "blueprints": [{"course_id": 10, "label": "BP-THE-101", "changes": {"exams": []}}],
    "sections": [
        {"course_id": 20, "course_code": "THE-101-A", "choice": 10,
         "options": [{"course_id": 10, "label": "BP-THE-101"}, {"course_id": 11, "label": "BP-THE-101-GA"}]},
        {"course_id": 21, "course_code": "THE-101-B", "choice": None,
         "options": [{"course_id": 10, "label": "BP-THE-101"}]},
    ],
    "stats": {"sections": 2}, "metrics": {},
}
OUTCOME = {"term": RESULT["term"], "blueprints": [], "sections": [], "stats": {"steps": 0}, "metrics": {}}


@pytest.fixture
def stub_update(monkeypatch):
    """Replace Prepare and Apply with stubs; records what each was given."""
    calls = {"plan": [], "apply": [], "canvases": []}

    async def plan(job, request_data, *, canvas):
        """Stand-in Prepare."""
        calls["plan"].append(request_data)
        calls["canvases"].append(canvas.base_url)
        return {**PLAN, "sections": [dict(s) for s in PLAN["sections"]]}

    async def apply(job, plan_result, choices, *, canvas):
        """Stand-in Apply."""
        calls["apply"].append(choices)
        calls["canvases"].append(canvas.base_url)
        return OUTCOME

    monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_plan", plan)
    monkeypatch.setattr("tools.catechism_assessment.routes.run_catechism_apply", apply)
    return calls


def prepared(client, registry, body=None):
    """Start a stubbed Prepare and wait for it; returns its job id."""
    job_id = client.post(f"{API}/plan", json=body or {**BODY, "courses": ["101"]}).json()["job_id"]
    wait_for_job(registry, job_id)
    return job_id


class TestUpdate:
    def test_plan_defaults_to_all_courses(self, client, registry, stub_update):
        """Without "courses", Prepare covers THE-101, 110 and 115."""
        prepared(client, registry, BODY)
        assert stub_update["plan"] == [{**BODY, "instance": "live", "courses": ["101", "110", "115"]}]

    @pytest.mark.parametrize("courses", [[], ["102"], "101"])
    def test_plan_bad_courses_are_422(self, client, stub_update, courses):
        """At least one course, and only THE-101/110/115."""
        assert client.post(f"{API}/plan", json={**BODY, "courses": courses}).status_code == 422

    def test_get_plan(self, client, registry, stub_update):
        """The plan is served without metrics; a review isn't a plan."""
        plan_id = prepared(client, registry)
        body = client.get(f"{API}/{plan_id}/plan").json()
        assert body["sections"][0]["choice"] == 10 and "metrics" not in body and "kind" not in body
        assert client.get(f"{API}/{plan_id}/outcome").status_code == 409

    def test_apply_uses_plan_choices_and_overrides(self, client, registry, stub_update):
        """Choices sent override the plan's; the rest keep the plan's."""
        plan_id = prepared(client, registry)
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id, "choices": {"21": 10}})
        assert response.status_code == 202
        wait_for_job(registry, response.json()["job_id"])
        assert stub_update["apply"] == [{20: 10, 21: 10}]
        outcome = client.get(f"{API}/{response.json()['job_id']}/outcome").json()
        live = {"key": "live", "label": "Live", "host": "school.instructure.com"}
        assert outcome == {"instance": live, **{k: v for k, v in OUTCOME.items() if k != "metrics"}}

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

    def test_apply_rejects_a_blueprint_not_offered(self, client, registry, stub_update):
        """A section can only go with one of its options."""
        plan_id = prepared(client, registry)
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id, "choices": {"21": 11}})
        assert response.status_code == 422 and "not one of its options" in response.json()["detail"]
        assert stub_update["apply"] == []

    def test_apply_needs_a_plan(self, client, registry, stub_work, stub_update):
        """Unknown jobs are 404; a review job is not a plan."""
        assert client.post(f"{API}/apply", json={"plan_job_id": "nope"}).status_code == 404
        review_id = finished_job(client, registry)
        assert client.post(f"{API}/apply", json={"plan_job_id": review_id}).status_code == 409


class TestInstances:
    def test_list_derives_beta_and_test_from_the_live_url(self, client):
        """Live is the dashboard's Canvas; Beta and Test follow Instructure's naming. No tokens are listed."""
        body = client.get(f"{API}/instances").json()
        assert body == [
            {"key": "live", "label": "Live", "host": "school.instructure.com", "configured": True},
            {"key": "beta", "label": "Beta", "host": "school.beta.instructure.com", "configured": True},
            {"key": "test", "label": "Test", "host": "school.test.instructure.com", "configured": True},
        ]
        assert "token" not in json.dumps(body)

    def test_env_url_overrides_and_odd_hosts_are_not_configured(self, client, monkeypatch):
        """CANVAS_BASE_URL_<X> wins; a live URL not on instructure.com gives no derived URL."""
        app.dependency_overrides[get_canvas] = lambda: SimpleNamespace(base_url="https://canvas.school.edu",
                                                                         http_client=None)
        monkeypatch.setenv("CANVAS_BASE_URL_TEST", "https://canvas-test.school.edu/")
        by_key = {i["key"]: i for i in client.get(f"{API}/instances").json()}
        assert by_key["beta"] == {"key": "beta", "label": "Beta", "host": None, "configured": False}
        assert by_key["test"]["host"] == "canvas-test.school.edu" and by_key["test"]["configured"]
        response = client.post(API, json={**BODY, "instance": "beta"})
        assert response.status_code == 422 and "CANVAS_BASE_URL_BETA" in response.json()["detail"]

    def test_unknown_instance_is_422(self, client, stub_work):
        """Only live, beta and test."""
        assert client.post(API, json={**BODY, "instance": "prod"}).status_code == 422

    def test_review_on_beta(self, client, registry, stub_work):
        """The review reads Beta, says so on the stream, and its rows and report carry the instance."""
        job_id = client.post(API, json={**BODY, "instance": "beta"}).json()["job_id"]
        wait_for_job(registry, job_id)
        assert stub_work.canvases == ["https://school.beta.instructure.com"]
        stream = client.get(f"{API}/{job_id}/stream").text
        assert "Running against Canvas Beta: school.beta.instructure.com" in stream
        rows = client.get(f"{API}/{job_id}/rows").json()
        assert rows["instance"] == {"key": "beta", "label": "Beta", "host": "school.beta.instructure.com"}
        disposition = client.get(f"{API}/{job_id}/download").headers["content-disposition"]
        assert "catechism_assessment_beta_" in disposition

    def test_live_rows_default_instance(self, client, registry, stub_work):
        """A live review's rows say Live."""
        rows = client.get(f"{API}/{finished_job(client, registry)}/rows").json()
        assert rows["instance"]["key"] == "live"

    def test_apply_uses_the_plans_instance(self, client, registry, stub_update):
        """A plan prepared on Test is applied on Test; Apply takes no instance of its own."""
        plan_id = prepared(client, registry, {**BODY, "courses": ["101"], "instance": "test"})
        assert client.get(f"{API}/{plan_id}/plan").json()["instance"]["key"] == "test"
        apply_id = client.post(f"{API}/apply", json={"plan_job_id": plan_id, "instance": "live"}).json()["job_id"]
        wait_for_job(registry, apply_id)
        assert stub_update["canvases"] == ["https://school.test.instructure.com"] * 2
        assert client.get(f"{API}/{apply_id}/outcome").json()["instance"]["key"] == "test"

    def test_apply_refuses_when_the_plans_instance_is_gone(self, client, registry, stub_update, monkeypatch):
        """If Beta stopped being configured after Prepare, Apply is refused rather than run on Live."""
        plan_id = prepared(client, registry, {**BODY, "courses": ["101"], "instance": "beta"})
        monkeypatch.delenv("CANVAS_TOKEN")
        response = client.post(f"{API}/apply", json={"plan_job_id": plan_id})
        assert response.status_code == 422 and stub_update["apply"] == []
