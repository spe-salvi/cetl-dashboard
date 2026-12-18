"""Prepare and Apply against a fake Canvas that records every write."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.catechism_assessment.checks import expected_exam
from tools.catechism_assessment.update import (
    CatechismWriter,
    resolve_choices,
    run_catechism_apply,
    run_catechism_plan,
)

BASE_URL = "https://canvas.test"
TERM = {"id": 121, "name": "2026-2027 - Fall"}
DATES = {
    "main": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
             "exam2": {"open": "2026-11-08", "close": "2026-11-14"}},
    "gaming": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-18"}},
}
RIGHT = {1: expected_exam("2026-09-06", "2026-09-12"), 2: expected_exam("2026-11-08", "2026-11-14")}


def bp_quiz(n, qid, *, locked=True, **dates):
    """A blueprint exam quiz."""
    return {"id": qid, "title": f"THE-101 CCC Assessment Exam {n}", "published": True,
            "restricted_by_master_course": locked, "time_limit": 25, "allowed_attempts": 1,
            **RIGHT[n], **dates}


def sec_quiz(n, qid, *, child, assignment_id=None):
    """A section exam quiz, synced from the blueprint (child) or not."""
    return {"id": qid, "title": f"THE-101 CCC Assessment Exam {n}", "published": True,
            "restricted_by_master_course": child, "is_master_course_child_content": child,
            "assignment_id": assignment_id, **RIGHT[n]}


class FakeCanvas:
    """
    Blueprint 10 (BP-THE-101): Exam 2 closes a day late and is unlocked;
    associated with section 20 (this term) and 99 (last year). Section 20
    has leftovers to clean up after the sync; section 21 is new (not
    associated) and clean. Writes are recorded in ``writes``.
    """

    def __init__(self):
        """Set up the reads and the state the writes change."""
        self.writes: list[tuple[str, str, dict]] = []
        self.sync_polls = 0
        self.fail: dict[tuple[str, str], int] = {}
        self.section20_modules = [
            {"id": 301, "name": "Catechism Assessment", "position": 1, "items_count": 3,
             "items": [{"type": "Quiz", "content_id": 2001}, {"type": "Quiz", "content_id": 2002},
                       {"type": "Page", "page_url": "cai-2"}]},
            {"id": 302, "name": "Week 1", "position": 2, "items_count": 1, "items": [{}]},
            {"id": 303, "name": "Week 2", "position": 3, "items_count": 1, "items": [{}]},
            {"id": 304, "name": "Catechism Assessment", "position": 4, "items_count": 0, "items": []},
            {"id": 305, "name": "Week 3", "position": 5, "items_count": 1, "items": [{}]},
        ]
        clean_modules = [
            {"id": 401, "name": "Week 1", "position": 1, "items_count": 1},
            {"id": 402, "name": "Week 2", "position": 2, "items_count": 1},
            {"id": 403, "name": "Catechism Assessment", "position": 3, "items_count": 3},
        ]
        self.gets = {
            "/api/v1/accounts/1/terms/121": TERM,
            "/api/v1/courses/10/quizzes": [bp_quiz(1, 1), bp_quiz(2, 2, locked=False,
                                                                  due_at="2026-11-16T04:59:00Z",
                                                                  lock_at="2026-11-16T04:59:00Z")],
            "/api/v1/courses/10/blueprint_templates/default": {"last_export_completed_at": None},
            "/api/v1/courses/10/blueprint_templates/default/unsynced_changes": [],
            "/api/v1/courses/10/blueprint_templates/default/associated_courses": [
                {"id": 20, "course_code": "THE-101-A", "term_name": "2026-2027 - Fall"},
                {"id": 99, "course_code": "THE-101-A", "term_name": "2025-2026 - Fall"},
            ],
            "/api/v1/courses/10/modules": [{"id": 100, "name": "Catechism Assessment", "position": 1,
                                            "items_count": 3}],
            "/api/v1/courses/10/blueprint_templates/default/migrations/7": self._poll,
            "/api/v1/courses/20/quizzes": [sec_quiz(1, 2001, child=True, assignment_id=5001),
                                           sec_quiz(2, 2002, child=True, assignment_id=5002),
                                           sec_quiz(1, 2003, child=False, assignment_id=5003)],
            "/api/v1/courses/20/pages": [
                {"title": "Catechism Assessment Information", "url": "cai",
                 "is_master_course_child_content": None},
                {"title": "Catechism Assessment Information", "url": "cai-2",
                 "is_master_course_child_content": True},
            ],
            "/api/v1/courses/20/assignment_groups": [
                {"id": 71, "name": "CCC Assessments", "assignments": [{"id": 5001}, {"id": 5002}]},
                {"id": 72, "name": "Assignments", "assignments": [{"id": 5003, "quiz_id": 2003}]},
            ],
            "/api/v1/courses/20/modules": lambda: self.section20_modules,
            "/api/v1/courses/21/quizzes": [sec_quiz(1, 2101, child=True), sec_quiz(2, 2102, child=True)],
            "/api/v1/courses/21/pages": [{"title": "Catechism Assessment Information", "url": "cai",
                                          "is_master_course_child_content": True}],
            "/api/v1/courses/21/assignment_groups": [
                {"id": 81, "name": "CCC Assessments", "assignments": [{"id": 1}]}],
            "/api/v1/courses/21/modules": clean_modules,
        }

    def _poll(self):
        """The sync is exporting on the first check and completed after."""
        self.sync_polls += 1
        return {"id": 7, "workflow_state": "exporting" if self.sync_polls == 1 else "completed"}

    def _write(self, method: str, path: str, form: dict):
        """Answer a write, changing state where a later read depends on it."""
        self.writes.append((method, path, form))
        key = (method, path)
        if self.fail.get(key):
            return httpx.Response(self.fail[key], json={"errors": [{"message": "nope"}]})
        if path.endswith("/migrations") and method == "POST":
            return httpx.Response(200, json={"id": 7, "workflow_state": "queued"})
        if method == "DELETE" and "/modules/" in path:
            mid = int(path.rsplit("/", 1)[1])
            self.section20_modules = [m for m in self.section20_modules if m["id"] != mid]
        if method == "PUT" and path == "/api/v1/courses/20/modules/301":
            order = {302: 1, 303: 2, 301: 3, 305: 4}
            self.section20_modules = sorted(
                [{**m, "position": order[m["id"]]} for m in self.section20_modules],
                key=lambda m: m["position"])
        return httpx.Response(200, json={"success": True})

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Route one request."""
        path = request.url.path
        query = parse_qs(request.url.query.decode())
        if request.method != "GET":
            return self._write(request.method, path, parse_qs(request.content.decode()))
        if path == "/api/v1/accounts/1/courses":
            if query.get("blueprint") == ["true"]:
                body = [{"id": 10, "name": "Foundations of Catholicism Blueprint", "course_code": "BP-THE-101"}]
            else:
                body = [
                    {"id": 20, "name": "Foundations", "course_code": "THE-101-A", "workflow_state": "available"},
                    {"id": 21, "name": "Foundations", "course_code": "THE-101-B", "workflow_state": "available"},
                ]
            return httpx.Response(200, json=body)
        if path not in self.gets:
            return httpx.Response(404, json={"errors": [{"message": "not found"}]})
        value = self.gets[path]
        return httpx.Response(200, json=value() if callable(value) else value)

    def client(self) -> CanvasClient:
        """A real CanvasClient talking to this fake."""
        return CanvasClient(base_url=BASE_URL, token="t",
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)))


@pytest.fixture(autouse=True)
def account(monkeypatch):
    """The update reads the account id from settings."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")


async def as_job(work):
    """Run ``work(job)`` as a real job and return the finished job."""
    job = JobRegistry().submit(tool="catechism_assessment", work=work)
    await job._task
    return job


async def prepare(fake: FakeCanvas, courses=("101", "110", "115")) -> dict:
    """Run Prepare and return its plan."""
    canvas = fake.client()
    job = await as_job(lambda job: run_catechism_plan(
        job, {"term_id": 121, "dates": DATES, "courses": list(courses)}, canvas=canvas))
    assert job.status == JobStatus.SUCCEEDED, job.snapshot()
    return job.result


async def apply(fake: FakeCanvas, plan: dict, choices=None):
    """Run Apply with the plan's choices (or ``choices``) and return the finished job."""
    canvas = fake.client()
    final = resolve_choices(plan, choices or {})
    writer = CatechismWriter(canvas, poll_seconds=0)
    return await as_job(lambda job: run_catechism_apply(job, plan, final, canvas=canvas, writer=writer))


class TestPrepare:
    async def test_plan_reads_only(self):
        fake = FakeCanvas()
        plan = await prepare(fake)
        assert fake.writes == []
        [bp] = plan["blueprints"]
        assert bp["label"] == "BP-THE-101"
        [exam] = bp["changes"]["exams"]
        assert exam["exam"] == 2 and exam["set_dates"] and exam["lock"]
        assert exam["from"] == "Nov 8 12:00 AM – Nov 15 11:59 PM"
        assert bp["changes"]["remove_other_terms"] == [
            {"course_id": 99, "course_code": "THE-101-A", "term_name": "2025-2026 - Fall"}]
        a, b = plan["sections"]
        assert (a["course_code"], a["choice"], a["current_blueprint_id"]) == ("THE-101-A", 10, 10)
        assert (b["course_code"], b["choice"], b["current_blueprint_id"]) == ("THE-101-B", 10, None)
        assert a["options"] == [{"course_id": 10, "label": "BP-THE-101", "campus": "main"}]
        assert plan["courses"] == ["101", "110", "115"]
        assert plan["stats"]["sections_to_choose"] == 0

    async def test_course_filter(self):
        plan = await prepare(FakeCanvas(), courses=("110",))
        assert plan["blueprints"] == [] and plan["sections"] == [] and plan["courses"] == ["110"]


class TestResolveChoices:
    PLAN = {"sections": [
        {"course_id": 20, "course_code": "A", "choice": 10, "options": [{"course_id": 10}, {"course_id": 11}]},
        {"course_id": 21, "course_code": "B", "choice": None, "options": [{"course_id": 10}]},
    ]}

    def test_defaults_and_overrides(self):
        assert resolve_choices(self.PLAN, {}) == {20: 10, 21: None}
        assert resolve_choices(self.PLAN, {20: 11, 21: 10}) == {20: 11, 21: 10}
        assert resolve_choices(self.PLAN, {20: None}) == {20: None, 21: None}

    def test_rejects_other_blueprints_and_sections(self):
        with pytest.raises(ValueError, match="not one of its options"):
            resolve_choices(self.PLAN, {21: 11})
        with pytest.raises(ValueError, match="Not in the plan"):
            resolve_choices(self.PLAN, {22: 10})


class TestApply:
    async def test_full_apply(self):
        fake = FakeCanvas()
        plan = await prepare(fake)
        job = await apply(fake, plan)
        assert job.status == JobStatus.SUCCEEDED, job.snapshot()

        writes = [(m, p) for m, p, _ in fake.writes]
        assert writes == [
            ("PUT", "/api/v1/courses/10/quizzes/2"),
            ("PUT", "/api/v1/courses/10/blueprint_templates/default/restrict_item"),
            ("PUT", "/api/v1/courses/10/blueprint_templates/default/update_associations"),
            ("PUT", "/api/v1/courses/10/blueprint_templates/default/update_associations"),
            ("POST", "/api/v1/courses/10/blueprint_templates/default/migrations"),
            ("DELETE", "/api/v1/courses/20/quizzes/2003"),
            ("DELETE", "/api/v1/courses/20/pages/cai"),
            ("DELETE", "/api/v1/courses/20/assignment_groups/72"),
            ("DELETE", "/api/v1/courses/20/modules/304"),
            ("PUT", "/api/v1/courses/20/modules/301"),
        ]
        forms = {(m, p): f for m, p, f in fake.writes}
        dates = forms[("PUT", "/api/v1/courses/10/quizzes/2")]
        assert dates["quiz[lock_at]"] == [RIGHT[2]["lock_at"]]
        assert dates["quiz[unlock_at]"] == [RIGHT[2]["unlock_at"]]
        assert forms[("PUT", "/api/v1/courses/10/blueprint_templates/default/restrict_item")] == {
            "content_type": ["quiz"], "content_id": ["2"], "restricted": ["true"]}
        remove, add = [f for m, p, f in fake.writes if p.endswith("update_associations")]
        assert remove == {"course_ids_to_remove[]": ["99"]}
        assert add == {"course_ids_to_add[]": ["21"]}
        assert forms[("PUT", "/api/v1/courses/20/modules/301")] == {"module[position]": ["3"]}
        assert fake.sync_polls == 2

        result = job.result
        [bp] = result["blueprints"]
        assert bp["synced"] and all(s["ok"] for s in bp["steps"])
        assert [s["label"] for s in bp["steps"]] == [
            "Exam 2 dates: Nov 8 12:00 AM – Nov 15 11:59 PM → Nov 8 12:00 AM – Nov 14 11:59 PM",
            "Lock Exam 2", "Remove 1 course(s) from BP-THE-101", "Add 1 section(s)", "Sync",
        ]
        a, b = result["sections"]
        assert [s["label"] for s in a["steps"]] == [
            "Delete duplicate Exam 1 (no lock icon)", "Delete duplicate page Catechism Assessment Information (cai)",
            "Delete empty assignment group 'Assignments'", "Delete empty 'Catechism Assessment' module",
            "Move the Catechism Assessment module right after Week 2",
        ]
        assert a["notes"] == []
        assert [s["label"] for s in b["steps"]] == ["Add to BP-THE-101"]
        assert result["stats"] == {"blueprints": 1, "blueprints_synced": 1, "sections": 2, "steps": 11,
                                   "failed_steps": 0, "sections_to_check": 0}

    async def test_failed_date_change_skips_sync_and_cleanup(self):
        fake = FakeCanvas()
        plan = await prepare(fake)
        fake.fail[("PUT", "/api/v1/courses/10/quizzes/2")] = 403
        job = await apply(fake, plan)
        assert job.status == JobStatus.SUCCEEDED
        assert not any(p.endswith("/migrations") for _, p, _ in fake.writes)
        assert not any(m == "DELETE" for m, _, _ in fake.writes)
        [bp] = job.result["blueprints"]
        assert not bp["synced"]
        assert bp["steps"][0]["ok"] is False and "403" in bp["steps"][0]["error"]
        assert bp["steps"][-1]["error"].startswith("Skipped")
        assert all("its blueprint didn't sync" in s["notes"][0] for s in job.result["sections"])

    async def test_failed_sync(self):
        fake = FakeCanvas()
        plan = await prepare(fake)
        fake.gets["/api/v1/courses/10/blueprint_templates/default/migrations/7"] = {
            "id": 7, "workflow_state": "imports_failed"}
        job = await apply(fake, plan)
        [bp] = job.result["blueprints"]
        assert bp["steps"][-1] == {"label": "Sync", "ok": False,
                                   "error": "The sync failed in Canvas (imports_failed)"}
        assert job.result["stats"]["blueprints_synced"] == 0

    async def test_skipped_section_and_moved_section(self):
        """A section set to none is left alone; one moved off a blueprint is removed first."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        plan["blueprints"].append({**plan["blueprints"][0], "course_id": 11, "label": "BP-THE-101-NEW",
                                   "changes": {"exams": [], "module_move": None,
                                               "remove_other_terms": [], "notes": []}})
        plan["sections"][0]["options"].append({"course_id": 11, "label": "BP-THE-101-NEW", "campus": "main"})
        fake.gets["/api/v1/courses/11/blueprint_templates/default/migrations/7"] = {
            "id": 7, "workflow_state": "completed"}
        job = await apply(fake, plan, {20: 11, 21: None})
        assoc = [(p, f) for m, p, f in fake.writes if p.endswith("update_associations")]
        assert assoc[0] == ("/api/v1/courses/10/blueprint_templates/default/update_associations",
                            {"course_ids_to_remove[]": ["20"]})
        assert assoc[1] == ("/api/v1/courses/11/blueprint_templates/default/update_associations",
                            {"course_ids_to_add[]": ["20"]})
        b = next(s for s in job.result["sections"] if s["course_id"] == 21)
        assert b["notes"] == ["No blueprint chosen: skipped"] and b["steps"] == []
        assert not any("/courses/21/" in p for _, p, _ in fake.writes)
