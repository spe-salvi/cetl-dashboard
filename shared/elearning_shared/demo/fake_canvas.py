"""
An in-memory Canvas REST API, served through ``httpx.MockTransport``.

``FakeCanvas.handle`` answers the Canvas endpoints the dashboard's tools
call, from a ``World``. Reads come straight from the world; writes
(publishing a course, deleting an enrollment, creating a course, copying
content, uploading a submission) change it in memory, so a run's effects
show up in the next run until the backend restarts.

Every response is a single page (no ``Link`` header), which the shared
``CanvasClient.paginate`` treats as the last page. Anything not
implemented returns a Canvas-style 404, which tools already handle.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, unquote

import httpx

from elearning_shared.demo.world import BASE_URL, World, _iso

Handler = Callable[..., httpx.Response]

_FILE_HOST = "https://files.demo.test"


def _json(data: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)


def _not_found(what: str = "The specified resource does not exist.") -> httpx.Response:
    return httpx.Response(404, json={"errors": [{"message": what}]})


def _form(request: httpx.Request) -> dict[str, list[str]]:
    """A url-encoded or JSON request body, as Canvas would read it."""
    body = request.content.decode("utf-8", "replace") if request.content else ""
    if body.startswith("{"):
        data = json.loads(body)
        flat: dict[str, list[str]] = {}

        def walk(prefix: str, value: Any) -> None:
            if isinstance(value, dict):
                for k, v in value.items():
                    walk(f"{prefix}[{k}]" if prefix else k, v)
            elif isinstance(value, list):
                flat.setdefault(prefix + "[]", []).extend(str(v) for v in value)
            else:
                flat.setdefault(prefix, []).append(str(value))
        walk("", data)
        return flat
    return parse_qs(body)


def _first(form: dict[str, list[str]], *keys: str) -> str | None:
    for k in keys:
        if form.get(k):
            return form[k][0]
    return None


class FakeCanvas:
    """Route table over a ``World``. One instance serves the whole demo backend."""

    def __init__(self, world: World | None = None) -> None:
        self.world = world or World()
        self._progress: dict[int, dict] = {}
        self._exports: dict[int, dict] = {}
        r = re.compile
        n = r"(\d+)"
        self._routes: list[tuple[str, re.Pattern, Handler]] = [
            ("GET", r(rf"/api/v1/accounts/{n}/terms"), self.terms),
            ("GET", r(rf"/api/v1/accounts/{n}/courses/sis_course_id:(.+)"), self.course_by_sis),
            ("GET", r(rf"/api/v1/accounts/{n}/courses"), self.account_courses),
            ("POST", r(rf"/api/v1/accounts/{n}/courses"), self.create_course),
            ("GET", r(rf"/api/v1/accounts/{n}/sub_accounts"), self.sub_accounts),
            ("GET", r(rf"/api/v1/accounts/{n}/users"), self.account_users),
            ("GET", r(rf"/api/v1/accounts/{n}/?"), self.account),
            ("GET", r(r"/api/v1/users/sis_user_id:(.+)"), self.user_by_sis),
            ("GET", r(rf"/api/v1/users/{n}/profile"), self.user_profile),
            ("GET", r(rf"/api/v1/users/{n}/logins"), self.user_logins),
            ("GET", r(rf"/api/v1/users/{n}/enrollments"), self.user_enrollments),
            ("GET", r(rf"/api/v1/users/{n}"), self.user),
            ("GET", r(r"/api/v1/courses/?"), self.my_courses),
            ("GET", r(rf"/api/v1/courses/{n}"), self.course),
            ("PUT", r(rf"/api/v1/courses/{n}"), self.update_course),
            ("GET", r(rf"/api/v1/courses/{n}/tabs"), self.tabs),
            ("GET", r(rf"/api/v1/courses/{n}/enrollments"), self.course_enrollments),
            ("POST", r(rf"/api/v1/courses/{n}/enrollments"), self.create_enrollment),
            ("DELETE", r(rf"/api/v1/courses/{n}/enrollments/{n}"), self.delete_enrollment),
            ("GET", r(rf"/api/v1/courses/{n}/modules/{n}/items"), self.module_items),
            ("GET", r(rf"/api/v1/courses/{n}/modules"), self.modules),
            ("GET", r(rf"/api/v1/courses/{n}/pages"), self.pages),
            ("GET", r(rf"/api/v1/courses/{n}/files"), self.files),
            ("GET", r(rf"/api/v1/courses/{n}/discussion_topics"), self.discussions),
            ("GET", r(r"/api/v1/announcements"), self.announcements),
            ("GET", r(rf"/api/v1/courses/{n}/assignment_groups"), self.assignment_groups),
            ("GET", r(rf"/api/v1/courses/{n}/assignments/{n}/submissions"), self.assignment_submissions),
            ("POST", r(rf"/api/v1/courses/{n}/assignments/{n}/submissions/{n}/files"), self.submission_file_slot),
            ("POST", r(rf"/api/v1/courses/{n}/assignments/{n}/submissions"), self.create_submission),
            ("GET", r(rf"/api/v1/courses/{n}/assignments/{n}"), self.assignment),
            ("GET", r(rf"/api/v1/courses/{n}/assignments"), self.assignments),
            ("GET", r(rf"/api/v1/courses/{n}/students/submissions"), self.student_submissions),
            ("GET", r(rf"/api/v1/courses/{n}/quizzes/{n}/submissions"), self.quiz_submissions),
            ("GET", r(rf"/api/v1/courses/{n}/quizzes"), self.classic_quizzes),
            ("GET", r(rf"/api/quiz/v1/courses/{n}/quizzes/{n}/items"), self.new_quiz_items),
            ("GET", r(rf"/api/quiz/v1/courses/{n}/quizzes"), self.new_quizzes),
            ("GET", r(rf"/api/v1/courses/{n}/analytics/student_summaries"), self.student_summaries),
            ("GET", r(rf"/api/v1/courses/{n}/analytics/users/{n}/activity"), self.user_activity),
            ("POST", r(rf"/api/v1/courses/{n}/content_exports"), self.create_export),
            ("GET", r(rf"/api/v1/courses/{n}/content_exports/{n}"), self.export),
            ("POST", r(rf"/api/v1/courses/{n}/content_migrations"), self.create_migration),
            ("GET", r(rf"/api/v1/progress/{n}"), self.progress),
            ("GET", r(rf"/api/v1/files/{n}/create_success"), self.file_created),
            ("GET", r(rf"/files/export_{n}\.imscc"), self.export_file),
        ]

    # ------------------------------------------------------------ dispatch

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request (the ``httpx.MockTransport`` handler)."""
        url = str(request.url)
        if url.startswith(_FILE_HOST):
            return self.file_upload(request)
        path = request.url.path.rstrip("/") or "/"
        for method, pattern, handler in self._routes:
            if method != request.method:
                continue
            m = pattern.fullmatch(path)
            if m:
                if request.method == "GET" and (request.url.params.get("page") or "1") != "1":
                    return _json([])         # everything fits on page 1
                return handler(request, *m.groups())
        return _not_found(f"Demo Canvas has no {request.method} {path}")

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _params(request: httpx.Request) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for k, v in request.url.params.multi_items():
            out.setdefault(k, []).append(v)
        return out

    def _include(self, request: httpx.Request) -> set[str]:
        return set(self._params(request).get("include[]", []))

    def _course_or_404(self, course_id: str) -> dict | None:
        return self.world.courses.get(int(course_id))

    @staticmethod
    def _search(items: list[dict], term: str | None, *fields: str) -> list[dict]:
        if not term:
            return items
        t = term.lower()
        return [i for i in items if any(t in str(i.get(f) or "").lower() for f in fields)]

    # ------------------------------------------------------------ accounts

    def terms(self, request, account_id):
        return _json({"enrollment_terms": [t.to_api() for t in self.world.terms]})

    def account(self, request, account_id):
        acct = next((a for a in self.world.accounts if a["id"] == int(account_id)), None)
        return _json(acct) if acct else _not_found()

    def sub_accounts(self, request, account_id):
        root = int(account_id)
        recursive = request.url.params.get("recursive") in ("true", "1")
        ids = self.world.account_and_descendants(root) - {root} if recursive else {
            a["id"] for a in self.world.accounts if a["parent_account_id"] == root}
        return _json([a for a in self.world.accounts if a["id"] in ids])

    def account_courses(self, request, account_id):
        w = self.world
        accounts = w.account_and_descendants(int(account_id))
        params = self._params(request)
        term = request.url.params.get("enrollment_term_id")
        include = set(params.get("include[]", []))
        courses = [c for c in w.courses.values() if c["account_id"] in accounts]
        if term:
            courses = [c for c in courses if str(c["enrollment_term_id"]) == term]
        courses = self._search(courses, request.url.params.get("search_term"), "name", "course_code", "sis_course_id")
        states = params.get("state[]")
        if states:
            courses = [c for c in courses if c["workflow_state"] in states]
        return _json([w.course_api(c, include) for c in sorted(courses, key=lambda c: c["id"])])

    def course_by_sis(self, request, account_id, sis):
        sis = unquote(sis)
        c = next((c for c in self.world.courses.values() if c.get("sis_course_id") == sis), None)
        return _json(self.world.course_api(c, self._include(request))) if c else _not_found()

    def create_course(self, request, account_id):
        form = _form(request)
        name = _first(form, "course[name]") or "New course"
        code = _first(form, "course[course_code]") or name
        course = self.world._add_course(term=None, account_id=int(account_id), sis=_first(form, "course[sis_course_id]"),
                                        code=code, name=name, state="unpublished")
        course["_kind"] = "portfolio"
        return _json(self.world.course_api(course))

    def account_users(self, request, account_id):
        users = list(self.world.users.values())
        users = self._search(users, request.url.params.get("search_term"), "name", "sortable_name", "login_id", "sis_user_id", "email")
        return _json(sorted(users, key=lambda u: u["sortable_name"]))

    # ------------------------------------------------------------ users

    def user(self, request, user_id):
        u = self.world.users.get(int(user_id))
        return _json(u) if u else _not_found()

    def user_by_sis(self, request, sis):
        sis = unquote(sis)
        u = next((u for u in self.world.users.values() if u.get("sis_user_id") == sis), None)
        return _json(u) if u else _not_found("The specified resource does not exist.")

    def user_profile(self, request, user_id):
        u = self.world.users.get(int(user_id))
        if not u:
            return _not_found()
        return _json({**u, "primary_email": u["email"], "time_zone": "America/New_York"})

    def user_logins(self, request, user_id):
        return _json(self.world.logins.get(int(user_id), []))

    def user_enrollments(self, request, user_id):
        return _json([e for e in self.world.enrollments if e["user_id"] == int(user_id)
                      and e["enrollment_state"] != "deleted"])

    # ------------------------------------------------------------ courses

    def my_courses(self, request):
        return _json([])

    def course(self, request, course_id):
        c = self._course_or_404(course_id)
        return _json(self.world.course_api(c, self._include(request))) if c else _not_found()

    def update_course(self, request, course_id):
        c = self._course_or_404(course_id)
        if not c:
            return _not_found()
        event = _first(_form(request), "course[event]")
        if event == "offer":
            c["workflow_state"] = "available"
        elif event == "claim":
            c["workflow_state"] = "unpublished"
        return _json(self.world.course_api(c))

    def tabs(self, request, course_id):
        return _json(self.world.content(int(course_id)).tabs) if self._course_or_404(course_id) else _not_found()

    def course_enrollments(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        params = self._params(request)
        rows = self.world.course_enrollments(int(course_id))
        types = set(params.get("type[]", [])) | set(params.get("type", []))
        role = params.get("role") or params.get("role[]")
        if role:
            types |= set(role)
        if types:
            rows = [e for e in rows if e["type"] in types]
        states = params.get("state[]")
        rows = [e for e in rows if e["enrollment_state"] in states] if states else [
            e for e in rows if e["enrollment_state"] in ("active", "invited")]
        return _json(rows)

    def create_enrollment(self, request, course_id):
        c = self._course_or_404(course_id)
        form = _form(request)
        uid = _first(form, "enrollment[user_id]")
        user = self.world.users.get(int(uid)) if uid and uid.isdigit() else None
        if not c or not user:
            return _not_found()
        e = self.world._enroll(c, user, _first(form, "enrollment[type]") or "TeacherEnrollment")
        return _json(e)

    def delete_enrollment(self, request, course_id, enrollment_id):
        e = next((e for e in self.world.enrollments if e["id"] == int(enrollment_id)
                  and e["course_id"] == int(course_id)), None)
        if not e:
            return _not_found()
        e["enrollment_state"] = "deleted"
        return _json(e)

    # ------------------------------------------------------------ content

    def modules(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        with_items = "items" in self._include(request)
        mods = self.world.content(int(course_id)).modules
        return _json([m if with_items else {k: v for k, v in m.items() if k != "items"} for m in mods])

    def module_items(self, request, course_id, module_id):
        mods = self.world.content(int(course_id)).modules if self._course_or_404(course_id) else []
        m = next((m for m in mods if m["id"] == int(module_id)), None)
        return _json(m["items"]) if m else _not_found()

    def pages(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        pages = self._search(self.world.content(int(course_id)).pages, request.url.params.get("search_term"), "title")
        with_body = "body" in self._include(request)
        return _json([p if with_body else {k: v for k, v in p.items() if k != "body"} for p in pages])

    def files(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        return _json(self._search(self.world.content(int(course_id)).files, request.url.params.get("search_term"),
                                  "display_name", "filename"))

    def discussions(self, request, course_id):
        return _json(self.world.content(int(course_id)).discussions) if self._course_or_404(course_id) else _not_found()

    def announcements(self, request):
        out = []
        for code in self._params(request).get("context_codes[]", []):
            cid = code.removeprefix("course_")
            if cid.isdigit() and int(cid) in self.world.courses:
                out += self.world.content(int(cid)).announcements
        return _json(out)

    def assignment_groups(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        groups = self.world.content(int(course_id)).assignment_groups
        if "assignments" in self._include(request):
            return _json(groups)
        return _json([{k: v for k, v in g.items() if k != "assignments"} for g in groups])

    def assignments(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        with_overrides = "overrides" in self._include(request)
        out = []
        for a in self.world.content(int(course_id)).assignments:
            a = dict(a)
            if not with_overrides:
                a.pop("overrides", None)
            out.append(a)
        return _json(out)

    def assignment(self, request, course_id, assignment_id):
        if not self._course_or_404(course_id):
            return _not_found()
        a = next((a for a in self.world.content(int(course_id)).assignments if a["id"] == int(assignment_id)), None)
        return _json(a) if a else _not_found()

    def assignment_submissions(self, request, course_id, assignment_id):
        if not self._course_or_404(course_id):
            return _not_found()
        return _json(self.world.content(int(course_id)).submissions.get(int(assignment_id), []))

    def student_submissions(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        by_user: dict[int, list[dict]] = {}
        for subs in self.world.content(int(course_id)).submissions.values():
            for s in subs:
                by_user.setdefault(int(s["user_id"]), []).append(s)
        return _json([{"user_id": uid, "submissions": subs} for uid, subs in by_user.items()])

    def classic_quizzes(self, request, course_id):
        return _json(self.world.content(int(course_id)).classic_quizzes) if self._course_or_404(course_id) else _not_found()

    def quiz_submissions(self, request, course_id, quiz_id):
        if not self._course_or_404(course_id):
            return _not_found()
        return _json({"quiz_submissions": self.world.content(int(course_id)).quiz_submissions.get(int(quiz_id), [])})

    def new_quizzes(self, request, course_id):
        return _json(self.world.content(int(course_id)).new_quizzes) if self._course_or_404(course_id) else _not_found()

    def new_quiz_items(self, request, course_id, quiz_id):
        if not self._course_or_404(course_id):
            return _not_found()
        return _json(self.world.content(int(course_id)).new_quiz_items.get(int(quiz_id), []))

    # ------------------------------------------------------------ analytics

    def student_summaries(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        cid = int(course_id)
        subs = self.world.content(cid).submissions
        out = []
        for s in self.world.students_in(cid):
            mine = [x for lst in subs.values() for x in lst if int(x["user_id"]) == s["id"]]
            missing = sum(1 for x in mine if x.get("missing"))
            late = sum(1 for x in mine if x.get("late"))
            views = (s["id"] * 7 + cid) % 240 + 12
            out.append({"id": s["id"], "page_views": views, "participations": views // 9,
                        "missing": missing, "late": late,
                        "tardiness_breakdown": {"missing": missing, "late": late, "on_time": len(mine) - missing - late,
                                                "floating": 0, "total": len(mine)}})
        return _json(out)

    def user_activity(self, request, course_id, user_id):
        e = next((e for e in self.world.course_enrollments(int(course_id)) if e["user_id"] == int(user_id)), None)
        if not e or not e.get("last_activity_at"):
            return _json({"page_views": {}, "participations": []})
        last = e["last_activity_at"]
        return _json({"page_views": {last[:13] + ":00:00Z": 4},
                      "participations": [{"created_at": last, "url": f"{BASE_URL}/courses/{course_id}"}]})

    # ------------------------------------------------------------ jobs: exports, copies

    def _new_progress(self, kind: str) -> dict:
        pid = self.world.new_id()
        self._progress[pid] = {"id": pid, "workflow_state": "completed", "completion": 100, "tag": kind,
                               "url": f"{BASE_URL}/api/v1/progress/{pid}"}
        return self._progress[pid]

    def progress(self, request, progress_id):
        p = self._progress.get(int(progress_id))
        return _json(p) if p else _not_found()

    def create_export(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        p = self._new_progress("content_export")
        eid = self.world.new_id()
        self._exports[eid] = {"id": eid, "export_type": "common_cartridge", "workflow_state": "exported",
                              "attachment": {"url": f"{BASE_URL}/files/export_{course_id}.imscc",
                                             "filename": f"course-{course_id}.imscc"}}
        return _json({**self._exports[eid], "workflow_state": "created", "progress_url": p["url"]})

    def export(self, request, course_id, export_id):
        e = self._exports.get(int(export_id))
        return _json(e) if e else _not_found()

    def export_file(self, request, course_id):
        """A tiny but valid Common Cartridge package for the course."""
        course = self.world.courses.get(int(course_id), {"name": "Course"})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("imsmanifest.xml",
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        f'<manifest identifier="demo_{course_id}"><metadata><title>{course["name"]}</title>'
                        "</metadata><organizations/><resources/></manifest>\n")
        return httpx.Response(200, content=buf.getvalue(), headers={"Content-Type": "application/zip"})

    def create_migration(self, request, course_id):
        if not self._course_or_404(course_id):
            return _not_found()
        p = self._new_progress("content_migration")
        return _json({"id": self.world.new_id(), "workflow_state": "running", "progress_url": p["url"],
                      "migration_type": "course_copy_importer"})

    # ------------------------------------------------------------ uploads (Upload Blank Submissions)

    def submission_file_slot(self, request, course_id, assignment_id, user_id):
        return _json({"upload_url": f"{_FILE_HOST}/upload", "upload_params": {"key": "demo"}})

    def file_upload(self, request):
        fid = self.world.new_id()
        self.world.uploaded_files[fid] = {"id": fid}
        return _json({"id": fid, "display_name": "blank.pdf"}, 201)

    def file_created(self, request, file_id):
        return _json({"id": int(file_id)})

    def create_submission(self, request, course_id, assignment_id):
        form = _form(request)
        uid = _first(form, "submission[user_id]", "as_user_id")
        subs = self.world.content(int(course_id)).submissions.setdefault(int(assignment_id), [])
        now = _iso(datetime.now(timezone.utc))
        for s in subs:
            if str(s["user_id"]) == str(uid):
                s.update(workflow_state="submitted", submitted_at=now, missing=False, attempt=1)
                return _json(s, 201)
        sub = {"id": self.world.new_id(), "assignment_id": int(assignment_id), "user_id": int(uid or 0),
               "workflow_state": "submitted", "submitted_at": now}
        subs.append(sub)
        return _json(sub, 201)

