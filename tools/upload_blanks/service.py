"""
Canvas work for upload_blanks: lookups for the pickers, the upload plan, and
the per-student blank-PDF upload.

Ported from the original tool's ``upload_blanks.py`` / ``canvas_search.py``,
onto the shared async ``CanvasClient`` (auth, retry, pagination) instead of
its own ``requests`` client. Courses are searched in the dashboard's
configured account (``CANVAS_ACCOUNT_ID``) rather than a discovered root
account.

**Canvas writes:** ``upload_blank_for_student`` uploads a file into a
student's submission folder and creates an ``online_upload`` submission on
their behalf. Everything else here only reads.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.upload_blanks import search
from tools.upload_blanks.exceptions import PlanError, SearchError, UploadError

logger = logging.getLogger(__name__)

BLANK_FILENAME = "blank.pdf"
TEST_STUDENT_NAME = "test student"
MIN_COURSE_QUERY = 3

# Search lists (a course's assignments and students, a term's courses) are
# kept briefly in memory so typing in a picker doesn't refetch them on every
# keystroke. The upload plan never uses this: it always reads fresh data.
LIST_CACHE_SECONDS = 120
_list_cache: dict[tuple, tuple[float, Any]] = {}


def clear_list_cache() -> None:
    """Forget every cached search list (used by tests)."""
    _list_cache.clear()


async def _cached(key: tuple, loader):
    """Return ``loader()``'s value, reusing one fetched in the last LIST_CACHE_SECONDS."""
    hit = _list_cache.get(key)
    if hit and time.monotonic() - hit[0] < LIST_CACHE_SECONDS:
        return hit[1]
    value = await loader()
    _list_cache[key] = (time.monotonic(), value)
    return value


def make_blank_pdf() -> bytes:
    """Build a minimal, valid one-page (US Letter) blank PDF."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref_pos
    return bytes(out)


# ---------------------------------------------------------------------------
# Shapes sent to the browser (Canvas can null any of these fields)
# ---------------------------------------------------------------------------

def assignment_problem(assignment: dict) -> str | None:
    """Why blank PDFs can't be uploaded to this assignment, or None if they can."""
    types = assignment.get("submission_types") or []
    if "online_upload" not in types:
        return f"Assignment does not accept file uploads (submission types: {', '.join(types) or 'none'})"
    allowed = [e.lower().lstrip(".") for e in assignment.get("allowed_extensions") or []]
    if allowed and "pdf" not in allowed:
        return f"Assignment only accepts {', '.join(allowed)} files; PDF is not allowed"
    return None


def course_json(c: dict) -> dict:
    """The course fields the picker shows."""
    term = c.get("term") or {}
    return {
        "id": c["id"], "name": c.get("name"), "sis_course_id": c.get("sis_course_id"),
        "course_code": c.get("course_code"), "workflow_state": c.get("workflow_state"),
        "term": term.get("name"), "term_start": term.get("start_at"),
        "total_students": c.get("total_students"),
    }


def assignment_json(a: dict) -> dict:
    """The assignment fields the picker shows, plus whether a blank PDF can be uploaded."""
    problem = assignment_problem(a)
    return {
        "id": a["id"], "name": a.get("name"), "due_at": a.get("due_at"),
        "published": a.get("published"), "html_url": a.get("html_url"),
        "uploadable": problem is None, "problem": problem,
    }


def student_json(u: dict) -> dict:
    """The student fields the picker, preview and results show."""
    return {
        "id": u["id"], "name": u.get("name"), "sortable_name": u.get("sortable_name"),
        "sis_user_id": u.get("sis_user_id"), "login_id": u.get("login_id"),
    }


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------

class UploadBlanksService:
    """Read-only Canvas lookups for one account: terms, course/assignment/student search, and the upload plan."""

    def __init__(self, canvas: CanvasClient, *, account_id: int) -> None:
        """Store the Canvas client and the account courses are searched in."""
        self._canvas = canvas
        self._account_id = account_id

    async def list_terms(self) -> list[dict]:
        """The account's terms, newest first, with the term in progress today flagged ``current``."""
        async def load():
            terms = await self._canvas.get_paginated_json(
                f"/api/v1/accounts/{self._account_id}/terms", params={"per_page": 100},
            )
            now = datetime.now(timezone.utc).isoformat()
            started = [t for t in terms if t.get("start_at") and t["start_at"] <= now]
            current = max(started, key=lambda t: t["start_at"], default=None)
            out = [
                {"id": t["id"], "name": t.get("name") or str(t["id"]),
                 "sis_term_id": t.get("sis_term_id"), "start_at": t.get("start_at"),
                 "current": t is current}
                for t in terms
            ]
            return sorted(out, key=lambda t: t["start_at"] or "", reverse=True)
        return await _cached((self._canvas.base_url, "terms", self._account_id), load)

    async def _account_courses(self, **params) -> list[dict]:
        """One Canvas course search in the account, with term and student count included."""
        params = {"per_page": 100, "include[]": ["term", "total_students"], **params}
        return await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/courses", params=params,
        )

    async def search_courses(self, query: str, term_id: int | None = None) -> dict:
        """
        Find a course by Canvas ID, SIS ID, course code or name.

        A number is tried as a Canvas course ID first. Text goes to Canvas's
        own substring search, then the "HST106" -> "HST-106" spelling, then,
        within a term, a fuzzy match over every course in it.
        """
        q = (query or "").strip()
        if q.isdigit():
            try:
                course = await self._canvas.get_json(
                    f"/api/v1/courses/{q}", params={"include[]": ["term", "total_students"]},
                )
                return search.result(match=course_json(course), options=[course_json(course)])
            except CanvasApiError as exc:
                if exc.status_code not in (401, 403, 404):
                    raise
                # Not a course ID we can see; search for it as text instead.
        if len(q) < MIN_COURSE_QUERY:
            raise SearchError(f"Type at least {MIN_COURSE_QUERY} characters to search for a course.")

        term_filter = {"enrollment_term_id": term_id} if term_id else {}
        courses = await self._account_courses(search_term=q, **term_filter)
        if not courses:
            variant = search.course_code_variant(q)
            if variant != q:
                courses = await self._account_courses(search_term=variant, **term_filter)
        if not courses and term_id:
            everything = await _cached(
                (self._canvas.base_url, "term_courses", self._account_id, term_id),
                lambda: self._account_courses(enrollment_term_id=term_id),
            )
            courses = search.fuzzy_filter_courses(q, everything)
        return search.rank_courses(q, [course_json(c) for c in courses])

    async def course_assignments(self, course_id: int) -> list[dict]:
        """A course's assignments in course order (cached briefly for the picker)."""
        async def load():
            rows = await self._canvas.get_paginated_json(
                f"/api/v1/courses/{course_id}/assignments",
                params={"per_page": 100, "order_by": "position"},
            )
            return [assignment_json(a) for a in rows]
        return await _cached((self._canvas.base_url, "assignments", course_id), load)

    async def search_assignments(self, course_id: int, query: str | None) -> dict:
        """Fuzzy-search a course's assignments by name."""
        return search.rank_assignments(query, await self.course_assignments(course_id))

    async def list_course_students(self, course_id: int) -> dict[int, dict]:
        """
        Active students keyed by user ID, without the Test Student. Always fresh.

        Only StudentEnrollment is requested, so the Test Student (a
        StudentViewEnrollment) is normally excluded already; the name check
        catches it if Canvas ever reports it otherwise.
        """
        enrollments = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/enrollments",
            params={"per_page": 100, "type[]": ["StudentEnrollment"], "state[]": ["active"]},
        )
        students: dict[int, dict] = {}
        for e in enrollments:
            if e.get("type") != "StudentEnrollment":
                continue
            user = dict(e.get("user") or {})
            if (user.get("name") or "").strip().lower() == TEST_STUDENT_NAME:
                continue
            user.setdefault("id", e.get("user_id"))
            if not user.get("sis_user_id"):
                user["sis_user_id"] = e.get("sis_user_id")
            students[e["user_id"]] = user
        return students

    async def search_students(self, course_id: int, query: str | None) -> dict:
        """Fuzzy-search a course's active students by name, SIS ID or login."""
        async def load():
            return [student_json(u) for u in (await self.list_course_students(course_id)).values()]
        students = await _cached((self._canvas.base_url, "students", course_id), load)
        return search.rank_students(query, students)

    async def build_plan(self, course_id: int, assignment_id: int, omit_ids: set[int]) -> dict:
        """
        Work out which students get a blank, and why the rest are skipped.

        Reads the assignment, the course's active students and the
        assignment's submissions fresh from Canvas (never cached), so a
        student who submitted a moment ago is not given a blank.

        Raises PlanError if the assignment can't take a PDF upload.
        """
        assignment = await self._canvas.get_json(
            f"/api/v1/courses/{course_id}/assignments/{assignment_id}",
        )
        problem = assignment_problem(assignment)
        if problem:
            raise PlanError(problem)

        students = await self.list_course_students(course_id)
        submissions = await self._canvas.get_paginated_json(
            f"/api/v1/courses/{course_id}/assignments/{assignment_id}/submissions",
            params={"per_page": 100},
        )
        already_submitted = {
            s.get("user_id") for s in submissions
            if s.get("submitted_at") or s.get("workflow_state") in ("submitted", "pending_review")
        }

        plan = {
            "assignment": {"id": assignment["id"], "name": assignment.get("name"),
                           "html_url": assignment.get("html_url")},
            "student_count": len(students),
            "targets": [], "already_submitted": [], "omitted": [],
        }
        ordered = sorted(students.items(), key=lambda kv: kv[1].get("sortable_name") or kv[1].get("name") or "")
        for uid, user in ordered:
            if uid in already_submitted:
                plan["already_submitted"].append(student_json(user))
            elif uid in omit_ids:
                plan["omitted"].append(student_json(user))
            else:
                plan["targets"].append(student_json(user))
        return plan


# ---------------------------------------------------------------------------
# The Canvas write
# ---------------------------------------------------------------------------

def _same_origin(url: httpx.URL, base_url: str) -> bool:
    """True when ``url`` is on the Canvas server itself (same scheme, host and port)."""
    base = httpx.URL(base_url)
    return (url.scheme, url.host, url.port) == (base.scheme, base.host, base.port)


async def upload_blank_for_student(
    canvas: CanvasClient, course_id: int, assignment_id: int, user_id: int, pdf_bytes: bytes,
) -> dict:
    """
    Submit ``pdf_bytes`` as ``user_id``'s submission: Canvas's three-step
    file upload, then an ``online_upload`` submission on their behalf.

    1. Ask Canvas for an upload slot in the student's submission folder.
    2. Send the file to the upload URL Canvas returns. That is usually a
       separate file host, so this request carries **no** Canvas token.
    3. Create the submission pointing at the uploaded file.

    Raises CanvasApiError / UploadError / httpx.TransportError on failure;
    the caller records the student as failed and carries on.
    """
    base = f"/api/v1/courses/{course_id}/assignments/{assignment_id}/submissions"

    pre = await canvas.request_json("POST", f"{base}/{user_id}/files", data={
        "name": BLANK_FILENAME, "size": len(pdf_bytes), "content_type": "application/pdf",
    })
    upload_url = (pre or {}).get("upload_url")
    if not upload_url:
        raise UploadError("Canvas did not return an upload URL for the file")

    upload = await canvas.http_client.post(
        upload_url,
        data=pre.get("upload_params") or {},
        files={"file": (BLANK_FILENAME, pdf_bytes, "application/pdf")},
        follow_redirects=False,
        timeout=120,
    )
    if upload.is_redirect:
        # Older flow: confirm the upload at the Canvas URL it redirects to.
        location = httpx.URL(upload_url).join(upload.headers["Location"])
        if not _same_origin(location, canvas.base_url):
            raise UploadError(f"Upload confirmation pointed away from Canvas ({location.host})")
        file_id = (await canvas.get_json(str(location)))["id"]
    elif upload.status_code >= 400:
        raise UploadError(f"File host rejected the upload (HTTP {upload.status_code})")
    else:
        file_id = upload.json()["id"]

    return await canvas.request_json("POST", base, data={
        "submission[submission_type]": "online_upload",
        "submission[file_ids][]": file_id,
        "submission[user_id]": user_id,
    }) or {}
