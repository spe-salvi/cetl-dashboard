"""
An in-memory Canvas for upload_blanks tests, served through httpx.MockTransport
behind a real CanvasClient. It records every request so tests can check what
was sent (and where the Canvas token went).
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs

import httpx

from elearning_shared.clients.canvas_client import CanvasClient

BASE_URL = "https://canvas.test"
FILE_HOST = "https://files.test"
TOKEN = "test-token"  # noqa: S105

COURSE_ID = 10
ASSIGNMENT_ID = 20


def student(uid, name, sortable=None, sis=None, login=None):
    """A Canvas user dict as it appears inside an enrollment."""
    return {"id": uid, "name": name, "sortable_name": sortable or name,
            "sis_user_id": sis, "login_id": login}


def enrollment(user, type_="StudentEnrollment"):
    """A Canvas enrollment wrapping ``user``."""
    return {"user_id": user["id"], "type": type_, "user": user, "sis_user_id": user.get("sis_user_id")}


class FakeCanvas:
    """Canned Canvas data plus a request log, exposed as an httpx handler."""

    def __init__(self):
        """Start with one uploadable assignment and three students, nobody submitted."""
        self.assignment = {"id": ASSIGNMENT_ID, "name": "Paper 1", "submission_types": ["online_upload"],
                           "allowed_extensions": [], "html_url": f"{BASE_URL}/courses/10/assignments/20"}
        self.assignments = [self.assignment,
                            {"id": 21, "name": "Discussion", "submission_types": ["discussion_topic"]}]
        self.users = [student(1, "Ann Able", "Able, Ann", "S1", "aable"),
                      student(2, "Bob Brown", "Brown, Bob", "S2", "bbrown"),
                      student(3, "Cat Cole", "Cole, Cat", "S3", "ccole")]
        self.enrollments = [enrollment(u) for u in self.users]
        self.submissions = [{"user_id": u["id"], "workflow_state": "unsubmitted", "submitted_at": None}
                            for u in self.users]
        self.courses = [{"id": COURSE_ID, "name": "World History", "sis_course_id": "202610-HST-106-A",
                         "course_code": "HST-106", "workflow_state": "available",
                         "term": {"name": "Fall 2026", "start_at": "2026-08-24T00:00:00Z"},
                         "total_students": 3}]
        self.terms = [{"id": 1, "name": "Spring 2026", "sis_term_id": "202620", "start_at": "2026-01-10T00:00:00Z"},
                      {"id": 2, "name": "Fall 2026", "sis_term_id": "202610", "start_at": "2026-08-24T00:00:00Z"},
                      {"id": 3, "name": "Fall 2099", "sis_term_id": "209910", "start_at": "2099-08-24T00:00:00Z"}]
        self.fail_upload_for: set[int] = set()   # user ids whose submission POST Canvas rejects (400)
        self.redirect_confirm = False            # use the older 3xx upload-confirm flow
        self.fail_paths: dict[str, int] = {}     # path -> HTTP status to return instead
        self.requests: list[httpx.Request] = []
        self.submitted_for: list[int] = []
        self._next_file_id = 900

    # -- helpers ------------------------------------------------------------

    def client(self) -> CanvasClient:
        """A real CanvasClient whose network is this fake."""
        http = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)

    def submit(self, uid):
        """Mark ``uid`` as having submitted the assignment."""
        for s in self.submissions:
            if s["user_id"] == uid:
                s.update(workflow_state="submitted", submitted_at="2026-09-01T12:00:00Z")

    def requests_to(self, host_prefix):
        """Every recorded request whose URL starts with ``host_prefix``."""
        return [r for r in self.requests if str(r.url).startswith(host_prefix)]

    # -- the handler ---------------------------------------------------------

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request from the canned data."""
        self.requests.append(request)
        url = str(request.url)
        path = request.url.path
        method = request.method

        if path in self.fail_paths:
            return httpx.Response(self.fail_paths[path], json={"errors": [{"message": "user not authorized"}]})
        if url.startswith(FILE_HOST):
            if self.redirect_confirm:
                return httpx.Response(303, headers={"Location": f"{BASE_URL}/api/v1/files/{self._next_file_id}/create_success"})
            self._next_file_id += 1
            return httpx.Response(201, json={"id": self._next_file_id})

        if method == "GET" and path.startswith("/api/v1/files/") and path.endswith("/create_success"):
            return httpx.Response(200, json={"id": int(path.split("/")[4])})
        if method == "GET" and path == "/api/v1/accounts/1/terms":
            return httpx.Response(200, json={"enrollment_terms": self.terms})
        if method == "GET" and path == "/api/v1/accounts/1/courses":
            q = (request.url.params.get("search_term") or "").lower()
            found = [c for c in self.courses
                     if not q or q in (c["name"] + c["sis_course_id"] + c["course_code"]).lower()]
            return httpx.Response(200, json=found)
        if method == "GET" and path.startswith("/api/v1/courses/") and path.count("/") == 4:
            cid = int(path.split("/")[-1])
            match = [c for c in self.courses if c["id"] == cid]
            return httpx.Response(200, json=match[0]) if match else httpx.Response(404, json={"errors": "not found"})
        if method == "GET" and path == f"/api/v1/courses/{COURSE_ID}/assignments":
            return httpx.Response(200, json=self.assignments)
        if method == "GET" and path == f"/api/v1/courses/{COURSE_ID}/assignments/{ASSIGNMENT_ID}":
            return httpx.Response(200, json=self.assignment)
        if method == "GET" and path == f"/api/v1/courses/{COURSE_ID}/enrollments":
            return httpx.Response(200, json=self.enrollments)
        if method == "GET" and path == f"/api/v1/courses/{COURSE_ID}/assignments/{ASSIGNMENT_ID}/submissions":
            return httpx.Response(200, json=self.submissions)

        files_prefix = f"/api/v1/courses/{COURSE_ID}/assignments/{ASSIGNMENT_ID}/submissions/"
        if method == "POST" and path.startswith(files_prefix) and path.endswith("/files"):
            return httpx.Response(200, json={"upload_url": f"{FILE_HOST}/upload",
                                             "upload_params": {"key": "abc"}})
        if method == "POST" and path == f"/api/v1/courses/{COURSE_ID}/assignments/{ASSIGNMENT_ID}/submissions":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            uid = int(form["submission[user_id]"])
            if uid in self.fail_upload_for:
                return httpx.Response(400, json={"errors": [{"message": "not allowed"}]})
            self.submitted_for.append(uid)
            return httpx.Response(201, json={"user_id": uid, "submitted_at": "2026-10-27T10:00:00Z"})

        return httpx.Response(404, json={"errors": f"unexpected {method} {url}"})


def form_of(request: httpx.Request) -> dict:
    """The url-encoded form body of a recorded request, as a dict."""
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def body_json(request: httpx.Request):
    """The JSON body of a recorded request."""
    return json.loads(request.content)
