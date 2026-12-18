"""Prepare and Apply against a fake Canvas that records every write."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus

from tools.respondus_settings.update import (
    LDB_NOTE,
    RespondusWriter,
    resolve_courses,
    run_respondus_apply,
    run_respondus_plan,
)

BASE_URL = "https://canvas.test"
CLASSIC_GUIDE = "Respondus Lockdown Browser Quick Start Guide Classic Quizzes"
NEW_GUIDE = "RLDB-QuickStartGuide-CanvasNewQuizzes-Student.pdf"
CLASSIC_PRACTICE = "Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam"
NEW_PRACTICE = "Test out Respondus New Quizzes - Requires Respondus LockDown Browser + Webcam"
DOWNLOAD_URL = "https://download.respondus.com/lockdown/download.php?id=1"
VIDEO_URL = "https://www.respondus.com/student-movie"

SOURCE_MODULES = [{"id": 15328, "name": "Respondus Lockdown Browser", "position": 1, "published": True, "items": [
    {"id": 1, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download",
     "external_url": DOWNLOAD_URL, "new_tab": True},
    {"id": 2, "type": "ExternalUrl", "title": "Lockdown Browser Intro Video for Students",
     "external_url": VIDEO_URL, "new_tab": True},
    {"id": 3, "type": "File", "content_id": 218667, "title": CLASSIC_GUIDE},
    {"id": 4, "type": "File", "content_id": 218668, "title": NEW_GUIDE},
    {"id": 5, "type": "Assignment", "content_id": 75684, "title": NEW_PRACTICE},
    {"id": 6, "type": "Quiz", "content_id": 30145, "title": CLASSIC_PRACTICE},
]}]


class FakeCanvas:
    """
    Course 50 (Classic exam, tab off, only a Course Information module) needs
    everything; course 51 has no Respondus exam; course 52 has a New Quizzes
    exam and nothing else. The source is course 1411. Writes are recorded in
    ``writes``; ``fail`` maps (method, path) to an error status.
    """

    def __init__(self):
        """Set up each course's state."""
        self.writes: list[tuple[str, str, dict]] = []
        self.fail: dict[tuple[str, str], int] = {}
        self.migrated: set[int] = set()
        self.migration_polls = 0
        self.new_quiz_polls = 0
        self.modules = {
            50: [{"id": 600, "name": "Course Information", "position": 1, "published": True, "items": []}],
            52: [],
        }
        self.next_id = 800

    def tabs(self, cid):
        """The LockDown Browser tab, turned off."""
        return [{"id": "home", "label": "Home"},
                {"id": "context_external_tool_186", "label": "LockDown Browser", "hidden": True,
                 "html_url": f"/courses/{cid}/external_tools/186"}]

    def classic_quizzes(self, cid):
        """Course 50's exam, plus the practice quiz once copied."""
        if cid != 50:
            return []
        quizzes = [{"id": 1, "title": "Midterm - Requires Respondus LockDown Browser", "published": True}]
        if 50 in self.migrated:
            quizzes.append({"id": 555, "title": CLASSIC_PRACTICE, "published": False})
        return quizzes

    def get(self, path: str, query: dict):
        """Answer a GET, or None for a 404."""
        if path == "/api/v1/accounts/1/courses":
            return [{"id": 50, "sis_course_id": "202610-BIO-133-OL-A", "name": "Biology"},
                    {"id": 51, "sis_course_id": "202610-ART-101-OL-A", "name": "Art"},
                    {"id": 52, "sis_course_id": "202610-HST-105-OL-A", "name": "History"}]
        if path == "/api/v1/courses/1411":
            return {"id": 1411, "name": "E-Learning File Sharing"}
        if path == "/api/v1/courses/1411/modules":
            return SOURCE_MODULES
        if path.startswith("/api/quiz/v1/courses/"):
            cid = int(path.split("/")[5])
            return [{"id": "500", "title": "Final - Requires Respondus"}] if cid == 52 else []
        parts = path.split("/")
        if len(parts) < 6 or not parts[4].isdigit():
            return None
        cid, rest = int(parts[4]), "/".join(parts[5:])
        if rest == "tabs":
            return self.tabs(cid)
        if rest == "quizzes":
            return self.classic_quizzes(cid)
        if rest in ("pages", "files"):
            return []
        if rest == "modules":
            return self.modules.get(cid, [])
        if rest == "folders/root":
            return {"id": 3}
        if rest.startswith("content_migrations/"):
            self.migration_polls += 1
            if self.migration_polls == 1:
                return {"id": 44, "workflow_state": "running"}
            self.migrated.add(cid)
            return {"id": 44, "workflow_state": "completed"}
        if rest == "assignments":
            return [{"id": 777, "name": NEW_PRACTICE}] if cid in self.migrated else []
        if rest == "assignments/777":
            self.new_quiz_polls += 1
            return {"id": 777, "workflow_state": "migrating" if self.new_quiz_polls == 1 else "unpublished"}
        return None

    def write(self, method: str, path: str, form: dict) -> httpx.Response:
        """Answer a write, changing state where a later read depends on it."""
        self.writes.append((method, path, form))
        if (method, path) in self.fail:
            return httpx.Response(self.fail[(method, path)], json={"errors": [{"message": "nope"}]})
        self.next_id += 1
        if path.endswith("/modules") and method == "POST":
            cid = int(path.split("/")[4])
            self.modules[cid].append({"id": 700, "name": form["module[name]"][0], "position": 2,
                                      "published": False, "items": []})
            return httpx.Response(200, json={"id": 700})
        if path.endswith("/copy_file"):
            return httpx.Response(200, json={"id": 999, "hidden": False, "locked": False})
        if path.endswith("/content_migrations"):
            return httpx.Response(200, json={"id": 44, "workflow_state": "queued"})
        return httpx.Response(200, json={"id": self.next_id})

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Route one request."""
        path = request.url.path
        if request.method != "GET":
            return self.write(request.method, path, parse_qs(request.content.decode()))
        body = self.get(path, parse_qs(request.url.query.decode()))
        if body is None:
            return httpx.Response(404, json={"errors": [{"message": "not found"}]})
        return httpx.Response(200, json=body)

    def client(self) -> CanvasClient:
        """A real CanvasClient talking to this fake."""
        return CanvasClient(base_url=BASE_URL, token="t",
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)))

    def write_paths(self):
        """(method, path) of each write, in order."""
        return [(m, p) for m, p, _ in self.writes]


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """The account and source course come from settings."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("RESPONDUS_SOURCE_COURSE_ID", "1411")


async def as_job(work):
    """Run ``work(job)`` as a real job and return the finished job."""
    job = JobRegistry().submit(tool="respondus_settings", work=work)
    await job._task
    return job


async def prepare(fake: FakeCanvas) -> dict:
    """Run Prepare and return its plan."""
    canvas = fake.client()
    job = await as_job(lambda job: run_respondus_plan(job, {"term_ids": [121], "delivery": "online"},
                                                      canvas=canvas))
    assert job.status == JobStatus.SUCCEEDED, job.snapshot()
    return job.result


async def apply(fake: FakeCanvas, plan: dict, course_ids):
    """Run Apply on ``course_ids`` and return the finished job."""
    canvas = fake.client()
    writer = RespondusWriter(canvas, poll_seconds=0, timeout_seconds=60)
    return await as_job(lambda job: run_respondus_apply(job, plan, course_ids, canvas=canvas, writer=writer))


class TestPrepare:
    async def test_plan_reads_only(self):
        """Prepare lists the courses with exams and their changes, and writes nothing."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        assert fake.writes == []
        assert plan["source"]["name"] == "E-Learning File Sharing"
        assert plan["source"]["url"] == f"{BASE_URL}/courses/1411"
        assert [c["course_id"] for c in plan["courses"]] == [50, 52]  # by name; Art has no exams
        bio = plan["courses"][0]
        assert bio["engines"] == ["Classic"]
        assert [a["kind"] for a in bio["actions"]] == [
            "enable_tab", "create_module", "publish_module", "add_link", "add_link", "copy_file", "copy_quiz"]
        assert "Classic Practice Quiz is Missing!" in bio["issues"]
        assert plan["stats"] == {"courses": 3, "with_exams": 2, "to_change": 2, "changes": 14,
                                 "no_exams": 1, "failed": 0, "to_review": 0}

    async def test_unusable_source_fails_the_job(self):
        """Without the source course the plan can't be made, and the error says why."""
        fake = FakeCanvas()
        canvas = fake.client()
        fake_get = fake.get
        fake.get = lambda path, q: None if path.startswith("/api/v1/courses/1411") else fake_get(path, q)
        job = await as_job(lambda job: run_respondus_plan(job, {"term_ids": [121]}, canvas=canvas))
        assert job.status == JobStatus.FAILED
        assert "Could not read the source course (1411)" in job.error


class TestResolveCourses:
    PLAN = {"courses": [
        {"course_id": 1, "actions": [{}], "error": None},
        {"course_id": 2, "actions": [], "error": None},
        {"course_id": 3, "actions": [{}], "error": None},
        {"course_id": 4, "actions": [], "error": "403"},
    ]}

    def test_courses_with_changes_minus_skipped(self):
        """Courses with nothing to change or that failed to read are never applied."""
        assert resolve_courses(self.PLAN, []) == [1, 3]
        assert resolve_courses(self.PLAN, [3]) == [1]

    def test_unknown_skip_is_an_error(self):
        """Leaving out a course that isn't in the plan is refused."""
        with pytest.raises(ValueError, match="Not in the plan"):
            resolve_courses(self.PLAN, [99])


class TestApply:
    async def test_classic_course_is_set_up(self):
        """Tab, module, copies, then module items in order, each a step that worked."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        job = await apply(fake, plan, [50])
        assert job.status == JobStatus.SUCCEEDED, job.snapshot()
        [course] = job.result["courses"]

        assert fake.write_paths() == [
            ("PUT", "/api/v1/courses/50/tabs/context_external_tool_186"),
            ("POST", "/api/v1/courses/50/modules"),
            ("PUT", "/api/v1/courses/50/modules/700"),
            ("POST", "/api/v1/folders/3/copy_file"),
            ("POST", "/api/v1/courses/50/content_migrations"),
            ("PUT", "/api/v1/courses/50/quizzes/555"),
            ("POST", "/api/v1/courses/50/modules/700/items"),   # Download link
            ("PUT", "/api/v1/courses/50/modules/700/items/807"),
            ("POST", "/api/v1/courses/50/modules/700/items"),   # Video link
            ("PUT", "/api/v1/courses/50/modules/700/items/809"),
            ("POST", "/api/v1/courses/50/modules/700/items"),   # guide
            ("POST", "/api/v1/courses/50/modules/700/items"),   # practice quiz
        ]
        forms = [f for _, _, f in fake.writes]
        assert forms[0] == {"hidden": ["false"]}
        assert forms[1] == {"module[name]": ["Respondus Lockdown Browser"], "module[position]": ["2"]}
        assert forms[3] == {"source_file_id": ["218667"], "on_duplicate": ["rename"]}
        assert forms[4] == {"migration_type": ["course_copy_importer"],
                            "settings[source_course_id]": ["1411"], "select[quizzes][]": ["30145"]}
        assert forms[6]["module_item[external_url]"] == [DOWNLOAD_URL]
        assert forms[10] == {"module_item[type]": ["File"], "module_item[title]": [CLASSIC_GUIDE],
                             "module_item[content_id]": ["999"]}
        assert forms[11] == {"module_item[type]": ["Quiz"], "module_item[title]": [CLASSIC_PRACTICE],
                             "module_item[content_id]": ["555"]}

        assert all(s["ok"] for s in course["steps"]), course["steps"]
        assert [s["label"] for s in course["steps"]][:3] == [
            "Turn on the LockDown Browser tab",
            "Create the “Respondus Lockdown Browser” module after “Course Information”",
            "Publish the “Respondus Lockdown Browser” module",
        ]
        assert course["notes"] == [LDB_NOTE.format(title=CLASSIC_PRACTICE)]
        assert course["ldb_url"] == f"{BASE_URL}/courses/50/external_tools/186"
        assert job.result["stats"] == {"courses": 1, "steps": len(course["steps"]), "failed_steps": 0,
                                       "courses_to_check": 1}

    async def test_new_quiz_is_waited_for_and_published(self):
        """A New Quizzes practice quiz is copied by its assignment, waited for, then published."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        job = await apply(fake, plan, [52])
        [course] = job.result["courses"]
        assert all(s["ok"] for s in course["steps"]), course["steps"]
        migration = next(f for m, p, f in fake.writes if p.endswith("/content_migrations"))
        assert migration["select[assignments][]"] == ["75684"]
        assert "select[quizzes][]" not in migration
        assert fake.new_quiz_polls == 2
        assert ("PUT", "/api/v1/courses/52/assignments/777") in fake.write_paths()
        quiz_item = [f for m, p, f in fake.writes if p.endswith("/items") and f["module_item[type]"] == ["Assignment"]]
        assert quiz_item[0]["module_item[content_id]"] == ["777"]

    async def test_a_failed_module_skips_placing_items(self):
        """When the module can't be created, items aren't placed; the other changes still happen."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        fake.fail[("POST", "/api/v1/courses/50/modules")] = 403
        job = await apply(fake, plan, [50])
        [course] = job.result["courses"]
        by_label = {s["label"]: s for s in course["steps"]}
        assert by_label["Turn on the LockDown Browser tab"]["ok"] is True
        assert by_label["Publish the “Respondus Lockdown Browser” module"]["error"] == \
            "Skipped: the module couldn't be created"
        assert by_label["Add the link “Respondus Lockdown Browser Download”"]["error"].startswith("Skipped:")
        assert not any(p.endswith("/items") for _, p in fake.write_paths())
        assert job.result["stats"]["failed_steps"] >= 5

    async def test_apply_rereads_the_course(self):
        """A course fixed since Prepare (tab turned on) isn't changed again."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        fake.tabs = lambda cid: [{"id": "context_external_tool_186", "label": "LockDown Browser", "hidden": None}]
        job = await apply(fake, plan, [50])
        assert ("PUT", "/api/v1/courses/50/tabs/context_external_tool_186") not in fake.write_paths()
        [course] = job.result["courses"]
        assert "Turn on the LockDown Browser tab" not in [s["label"] for s in course["steps"]]

    async def test_unreadable_course_is_a_note(self):
        """A course that can't be read again is left unchanged, with a note."""
        fake = FakeCanvas()
        plan = await prepare(fake)
        fake_get = fake.get
        fake.get = lambda path, q: None if path == "/api/v1/courses/50/tabs" else fake_get(path, q)
        job = await apply(fake, plan, [50])
        [course] = job.result["courses"]
        assert course["steps"] == []
        assert course["notes"][0].startswith("Could not read the course:")
        assert fake.writes == []


class ExtraClassicCanvas(FakeCanvas):
    """Course 52 (New Quizzes exam) also has a module holding the Classic guide and practice quiz."""

    def __init__(self):
        """Give course 52 a Respondus module with what only a Classic course needs."""
        super().__init__()
        self.modules[52] = [{"id": 610, "name": "Respondus Lockdown Browser", "position": 1, "published": True,
                             "items": [{"id": 611, "type": "File", "content_id": 41, "title": CLASSIC_GUIDE},
                                       {"id": 612, "type": "Quiz", "content_id": 556, "title": CLASSIC_PRACTICE}]}]

    def classic_quizzes(self, cid):
        """Course 52's extra Classic practice quiz."""
        if cid == 52:
            return [{"id": 556, "title": CLASSIC_PRACTICE, "published": True}]
        return super().classic_quizzes(cid)


class TestDelete:
    async def test_unused_engine_items_are_deleted_last(self):
        """The Classic guide and practice quiz leave the module, then are deleted, after the rest."""
        fake = ExtraClassicCanvas()
        plan = await prepare(fake)
        job = await apply(fake, plan, [52])
        [course] = job.result["courses"]
        assert all(s["ok"] for s in course["steps"]), course["steps"]
        assert fake.write_paths()[-4:] == [
            ("DELETE", "/api/v1/courses/52/modules/610/items/611"),
            ("DELETE", "/api/v1/files/41"),
            ("DELETE", "/api/v1/courses/52/modules/610/items/612"),
            ("DELETE", "/api/v1/courses/52/quizzes/556"),
        ]
        assert [s["label"] for s in course["steps"]][-2:] == [
            f"Delete the Classic guide “{CLASSIC_GUIDE}” from the course (no Classic exams)",
            f"Delete the Classic practice quiz “{CLASSIC_PRACTICE}” from the course (no Classic exams)",
        ]

    async def test_a_refused_delete_is_a_failed_step(self):
        """One delete failing doesn't stop the next."""
        fake = ExtraClassicCanvas()
        plan = await prepare(fake)
        fake.fail[("DELETE", "/api/v1/files/41")] = 403
        job = await apply(fake, plan, [52])
        [course] = job.result["courses"]
        assert [s["ok"] for s in course["steps"]][-2:] == [False, True]
        assert job.result["stats"]["failed_steps"] == 1
