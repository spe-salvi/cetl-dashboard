"""Tests for the service's Canvas reads and the whole review, against a fake Canvas."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.catechism_assessment.orchestration import run_catechism_review
from tools.catechism_assessment.service import CatechismService, TermNotFound

BASE_URL = "https://canvas.test"

TERM = {"id": 121, "name": "2026-2027 - Fall",
        "start_at": "2026-08-17T04:00:00Z", "end_at": "2026-12-23T05:00:00Z"}
EXAM1 = dict(unlock_at="2026-09-06T04:00:00Z", due_at="2026-09-13T03:59:59Z", lock_at="2026-09-13T03:59:59Z")
EXAM2 = dict(unlock_at="2026-11-08T05:00:00Z", due_at="2026-11-15T04:59:59Z", lock_at="2026-11-15T04:59:59Z")


def exam(n, qid, *, child, **dates):
    """A quiz payload for CCC exam `n`."""
    return {"id": qid, "title": f"THE-101 CCC Assessment Exam {n}", "published": True,
            "restricted_by_master_course": True, "is_master_course_child_content": child,
            "time_limit": 25, "allowed_attempts": 1, "question_count": 50, "points_possible": 50.0,
            **(EXAM1 if n == 1 else EXAM2), **dates}


DATES = {
    "main": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
             "exam2": {"open": "2026-11-08", "close": "2026-11-14"}},
    "gaming": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-18"}},
}

SECTION_MODULES = [{"name": "Week 1", "position": 1, "items_count": 2},
                   {"name": "Week 2", "position": 2, "items_count": 2},
                   {"name": "Catechism Assessment", "position": 3, "items_count": 3},
                   {"name": "Week 3", "position": 4, "items_count": 2}]


def fake_canvas(overrides=None, blueprint_code="BP-THE-101"):
    """
    A fake Canvas with one Catechism blueprint (10) associated with
    section 20 and an old course 99, a non-Catechism blueprint (11), an
    archived one (12), a sandbox (14), and sections 20 (clean) and 21 (unassociated, with
    a duplicate information page). `overrides` maps a path to a response.
    """
    overrides = overrides or {}
    routes = {
        "/api/v1/accounts/1/terms/121": TERM,
        "/api/v1/courses/10/quizzes": [exam(1, 1, child=False), exam(2, 2, child=False),
                                       {"id": 3, "title": "Reading quiz"}],
        "/api/v1/courses/11/quizzes": [],
        "/api/v1/courses/10/blueprint_templates/default": {"last_export_completed_at": "2026-08-25T12:59:19Z"},
        "/api/v1/courses/10/blueprint_templates/default/unsynced_changes": [{"id": 1}],
        "/api/v1/courses/10/blueprint_templates/default/associated_courses": [
            {"id": 20, "course_code": "THE-101-A", "term_name": "2026-2027 - Fall"},
            {"id": 99, "course_code": "THE-101-A", "term_name": "2025-2026 - Fall"},
        ],
        "/api/v1/courses/10/modules": [{"id": 100, "name": "Catechism Assessment", "position": 1,
                                        "items_count": 3}],
        "/api/v1/courses/20/quizzes": [exam(1, 201, child=True), exam(2, 202, child=True)],
        "/api/v1/courses/21/quizzes": [exam(1, 211, child=False), exam(2, 212, child=False)],
        "/api/v1/courses/20/modules": SECTION_MODULES,
        "/api/v1/courses/21/modules": SECTION_MODULES,
        "/api/v1/courses/20/pages": [{"title": "Catechism Assessment Information"}],
        "/api/v1/courses/21/pages": [{"title": "Catechism Assessment Information"}] * 2,
        "/api/v1/courses/20/assignment_groups": [{"name": "CCC Assessments", "assignments": [{"id": 1}]}],
        "/api/v1/courses/21/assignment_groups": [{"name": "CCC Assessments", "assignments": [{"id": 1}]}],
    }
    routes.update(overrides)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Answer from `routes`; account course listings depend on the query."""
        path = request.url.path
        query = parse_qs(request.url.query.decode())
        seen.append((request.method, path, query))
        if path == "/api/v1/accounts/1/courses":
            if query.get("blueprint") == ["true"]:
                body = [
                    {"id": 10, "name": "Foundations of Catholicism Blueprint", "course_code": blueprint_code},
                    {"id": 11, "name": "The Word of God On-Ground Blueprint", "course_code": "BP-THE-110-OG"},
                    {"id": 14, "name": "SND-THE-110-OL-SUMMER25(OL-2)",
                     "course_code": "SND-THE-110-OL-SUMMER25(OL-2)"},
                    {"id": 12, "name": "THE-110 CCC Blueprint - archived", "course_code": "CCC-110-OG"},
                    {"id": 13, "name": "Philosophy blueprint", "course_code": "BP-PHL-101"},
                ]
            else:
                assert query.get("enrollment_term_id") == ["121"]
                body = [
                    {"id": 20, "name": "Foundations", "course_code": "THE-101-A",
                     "sis_course_id": "202610-THE-101-A", "workflow_state": "available"},
                    {"id": 21, "name": "Foundations", "course_code": "THE-101-B",
                     "sis_course_id": None, "workflow_state": "unpublished"},
                    {"id": 22, "name": "Sandbox", "course_code": "SND-THE-101-OL"},
                    {"id": 23, "name": "Old blueprint", "course_code": "THE-101-X", "blueprint": True},
                    {"id": 24, "name": "GK", "course_code": "THE-101-GK", "workflow_state": "available"},
                    {"id": 25, "name": "GK", "course_code": "THE-101-GK-CC", "workflow_state": "available"},
                ]
            return httpx.Response(200, json=body)
        if path not in routes:
            return httpx.Response(404, json={"errors": [{"message": "not found"}]})
        value = routes[path]
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value)

    client = CanvasClient(base_url=BASE_URL, token="t",
                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return client, seen


@pytest.fixture(autouse=True)
def account(monkeypatch):
    """The review reads the account id from settings."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip retry backoff for the 5xx test."""
    async def fake_sleep(_delay):
        return None
    monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)


async def run(canvas, events=None, dates=DATES):
    """Run the review as a real job, recording its events in `events`, and return the job."""
    registry = JobRegistry()

    async def work(job):
        """The review, with job.emit also recording each event."""
        if events is not None:
            emit = job.emit

            def recording_emit(event_type, **data):
                events.append((event_type, data))
                emit(event_type, **data)
            job.emit = recording_emit
        return await run_catechism_review(job, {"term_id": 121, "dates": dates}, canvas=canvas)

    job = registry.submit(tool="catechism_assessment", work=work)
    await job._task
    return job


class TestService:
    async def test_sections_keep_only_the_courses(self):
        """Sandboxes, blueprints and GK sections are dropped; published comes from workflow_state."""
        canvas, _ = fake_canvas()
        sections = await CatechismService(canvas, account_id=1).list_sections(121)
        assert [(s.course_id, s.course_number, s.published, s.sis_course_id, s.campus)
                for s in sections] == [
            (20, "101", True, "202610-THE-101-A", "main"), (21, "101", False, "", "main"),
        ]

    async def test_blueprint_candidates_skip_archived_and_other_courses(self):
        """Archived, sandbox and non-THE blueprints are never read."""
        canvas, _ = fake_canvas()
        candidates = await CatechismService(canvas, account_id=1).list_blueprint_candidates()
        assert [c["id"] for c in candidates] == [10, 11]

    async def test_course_filter(self):
        """Only the requested courses' sections and blueprints are listed."""
        canvas, _ = fake_canvas()
        svc = CatechismService(canvas, account_id=1)
        assert [c["id"] for c in await svc.list_blueprint_candidates(("110",))] == [11]
        assert await svc.list_sections(121, ("110", "115")) == []

    async def test_blueprint_without_exams_is_none(self):
        """A THE blueprint with no CCC exam isn't a Catechism blueprint; only its quizzes are read."""
        canvas, seen = fake_canvas()
        assert await CatechismService(canvas, account_id=1).read_blueprint({"id": 11}) is None
        assert [p for _, p, _ in seen] == ["/api/v1/courses/11/quizzes"]

    async def test_unknown_term(self):
        """A 404 for the term is a TermNotFound."""
        canvas, _ = fake_canvas({"/api/v1/accounts/1/terms/121": httpx.Response(404)})
        with pytest.raises(TermNotFound):
            await CatechismService(canvas, account_id=1).get_term(121)

    async def test_only_gets(self):
        """The review never writes to Canvas."""
        canvas, seen = fake_canvas()
        await run(canvas)
        assert seen and {method for method, _, _ in seen} == {"GET"}


class TestReview:
    async def test_full_review(self):
        """Blueprint 10 and sections 20/21 come out with the expected issues and facts."""
        canvas, _ = fake_canvas()
        job = await run(canvas)
        assert job.status == JobStatus.SUCCEEDED, job.snapshot()
        result = job.result

        assert result["term"]["name"] == "2026-2027 - Fall"
        assert result["dates"] == DATES
        [bp] = result["blueprints"]
        assert bp["course_code"] == "BP-THE-101" and bp["campus"] == "main"
        assert bp["sections_this_term"] == 1 and bp["other_term_associations"] == 1
        assert bp["url"] == "https://canvas.test/courses/10"
        assert bp["exam1"]["due_at_local"] == "Sat Sep 12, 2026 11:59 PM"
        assert bp["last_sync_local"] == "Tue Aug 25, 2026 8:59 AM"
        assert bp["issues"] == ["1 unsynced change: sync the blueprint",
                                "1 associated course from other terms: remove the old associations"]

        a, b = result["sections"]
        assert a["course_code"] == "THE-101-A" and a["blueprint"] == "BP-THE-101"
        assert a["issues"] == [] and a["module_after"] == "Week 2"
        assert a["exam2"]["quiz_id"] == 202
        assert b["blueprint"] == "" and b["blueprint_id"] is None
        assert b["issues"] == [
            "Not associated with a Catechism Assessment blueprint",
            "Exam 1 did not come from the blueprint (no lock icon)",
            "Exam 2 did not come from the blueprint (no lock icon)",
            "2 'Catechism Assessment Information' pages: keep one, delete 1",
        ]
        assert result["stats"] == {
            "blueprints": 1, "blueprints_in_use": 1, "blueprints_with_issues": 1,
            "sections": 2, "sections_with_issues": 1, "sections_unassociated": 1, "failed": 0,
        }

    async def test_progress_events(self):
        """One progress event per blueprint candidate and section, ending at 100%."""
        canvas, _ = fake_canvas()
        events = []
        await run(canvas, events)
        progress = [data for kind, data in events if kind == "progress"]
        assert len(progress) == 5  # the 0% event, 2 blueprint candidates, 2 sections
        assert progress[-1] == {"completed": 4, "total": 4, "pct": 100, "desc": "Checking sections"}

    async def test_one_failed_section_is_a_row_not_a_failed_job(self, no_sleep):
        """A section whose reads fail gets an error row; the rest is still reviewed."""
        canvas, _ = fake_canvas({"/api/v1/courses/21/modules": httpx.Response(500)})
        job = await run(canvas)
        assert job.status == JobStatus.SUCCEEDED
        b = next(s for s in job.result["sections"] if s["course_id"] == 21)
        assert b["error"] and b["issues"][0].startswith("Could not check:")
        assert job.result["stats"]["failed"] == 1

    async def test_one_failed_blueprint_is_a_row(self):
        """A blueprint whose reads fail is listed with its error."""
        canvas, _ = fake_canvas({
            "/api/v1/courses/10/blueprint_templates/default": httpx.Response(403, json={"errors": "no"}),
        })
        job = await run(canvas)
        assert job.status == JobStatus.SUCCEEDED
        bp = next(b for b in job.result["blueprints"] if b["course_id"] == 10)
        assert bp["error"] and bp["exam1"] is None
        # Its sections can't be matched to it, so they read as unassociated.
        assert job.result["stats"]["sections_unassociated"] == 2

    async def test_unknown_term_fails_the_job(self):
        """A bad term id makes the whole review meaningless."""
        canvas, _ = fake_canvas({"/api/v1/accounts/1/terms/121": httpx.Response(404)})
        job = await run(canvas)
        assert job.status == JobStatus.FAILED


class TestExpectedDates:
    async def test_wrong_dates_are_flagged_on_blueprint_and_sections(self):
        """Exam 2 entered as closing Nov 15: the blueprint is wrong, and so is the synced section."""
        dates = {**DATES, "main": {**DATES["main"], "exam2": {"open": "2026-11-08", "close": "2026-11-15"}}}
        canvas, _ = fake_canvas()
        job = await run(canvas, dates=dates)
        [bp] = job.result["blueprints"]
        assert any(i.startswith("Exam 2 dates are Nov 8 12:00 AM – Nov 14 11:59 PM; "
                                "expected Nov 8 12:00 AM – Nov 15 11:59 PM") for i in bp["issues"])
        a = next(s for s in job.result["sections"] if s["course_id"] == 20)
        assert a["issues"] == [
            "Exam 2 dates are Nov 8 12:00 AM – Nov 14 11:59 PM; expected Nov 8 12:00 AM – "
            "Nov 15 11:59 PM: fix the blueprint, then sync"
        ]

    async def test_gaming_blueprint_uses_gaming_dates(self):
        """A Gaming blueprint closing Exam 2 on Nov 14 is wrong against the Gaming dates."""
        canvas, _ = fake_canvas(blueprint_code="BP-THE-101-GA")
        job = await run(canvas)
        [bp] = job.result["blueprints"]
        assert bp["campus"] == "gaming"
        assert any("expected Nov 8 12:00 AM – Nov 18 11:59 PM" in i for i in bp["issues"])
        a = next(s for s in job.result["sections"] if s["course_id"] == 20)
        assert any("a Gaming, Austria blueprint" in i for i in a["issues"])
