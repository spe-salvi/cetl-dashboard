"""
The fake university behind demo mode.

``World`` builds one consistent, made-up Canvas instance: an account tree,
terms, people, courses, enrollments and per-course content (tabs, modules,
pages, files, assignments, quizzes, submissions, analytics). Every tool in
demo mode reads from the same ``World``, so a student who appears in one
report has the same name, SIS ID and courses in every other.

Everything is generated from fixed seeds, so the demo looks the same on
every run. Nothing here is real: names come from short generic lists, and
the one course that started life as real Canvas data (the Accommodations
Audit sample, ``tools/accommodations_audit/dumps``) was anonymized before
it was committed.

The IDs that tools hard-code are honoured, so the tools need no demo
special cases: terms 118 / 121 / 122 (``delete_inactive/term_config.py``),
sub-account 204 (student organizations), 212-216 (faculty portfolios) and
362 / 368 (portfolio review copies).
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_URL = "https://canvas.demo.test"
NEW_QUIZ_LTI_URL = "https://demo.quiz-lti-pdx-prod.instructure.com"
ROOT_ACCOUNT_ID = 1

# Turnitin Clarity launch URLs (tools/tii_clarity_courses/service.py matches these exactly).
CLARITY_WRITING_URL = "https://lti.int.turnitin.com/launch/athena"
CLARITY_STANDARD_URL = "https://lti.int.turnitin.com/launch/lfw"

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ACCOMMODATIONS_DUMPS = _REPO_ROOT / "tools" / "accommodations_audit" / "dumps"

FIRST_NAMES = [
    "Aaron", "Abigail", "Adrian", "Alana", "Alex", "Amelia", "Andre", "Anna", "Ben", "Bianca",
    "Caleb", "Camila", "Carter", "Chloe", "Daniel", "Daria", "Dylan", "Elena", "Eli", "Emma",
    "Ethan", "Fiona", "Gabe", "Grace", "Hannah", "Isaac", "Isla", "Jack", "Jade", "James",
    "Julia", "Kai", "Kara", "Leo", "Lila", "Lucas", "Maya", "Miles", "Mia", "Nadia",
    "Noah", "Nora", "Owen", "Paige", "Ruby", "Sam", "Sara", "Theo", "Tessa", "Vera",
    "Wes", "Zoe", "Iris", "Jonah", "Lena", "Mateo", "Olive", "Rhea", "Silas", "Talia",
]
LAST_NAMES = [
    "Abbott", "Barrett", "Bishop", "Calder", "Castillo", "Chandler", "Delgado", "Donovan", "Ellison", "Ferris",
    "Fleming", "Garner", "Gibbs", "Hale", "Harper", "Ingram", "Jensen", "Keller", "Lambert", "Lowe",
    "Maddox", "Marsh", "Nash", "Novak", "Ortega", "Osborne", "Pace", "Porter", "Quill", "Ramos",
    "Reyes", "Rowe", "Sawyer", "Serrano", "Sloan", "Tate", "Thorne", "Underwood", "Vance", "Vaughn",
    "Wade", "Walsh", "Webb", "Whitaker", "Yates", "Zamora", "Archer", "Benton", "Crane", "Dunn",
]

# (department, number, title). 500+ is a graduate course.
CATALOG = [
    ("PSY", 105, "General Psychology"), ("PSY", 307, "Abnormal Psychology"),
    ("HST", 106, "World Civilization"), ("HST", 207, "History of the United States I"),
    ("THE", 101, "Introduction to Theology"), ("THE", 115, "Moral Theology"),
    ("PHL", 113, "Philosophy of the Human Person"), ("PHL", 212, "Foundations of Ethics"),
    ("BIO", 101, "Principles of Biology"), ("CHM", 110, "General Chemistry I"),
    ("MTH", 161, "Calculus I"), ("ENG", 101, "College Composition"),
    ("BUS", 210, "Principles of Management"), ("ACC", 304, "Intermediate Accounting"),
    ("NUR", 220, "Health Assessment"), ("EDU", 300, "Educational Psychology"),
    ("COM", 205, "Public Speaking"), ("CSC", 120, "Programming I"),
    ("THE", 631, "Christology"), ("BUS", 601, "Organizational Leadership"),
    ("EDU", 520, "Curriculum Design"), ("CAT", 601, "Foundations of Catechesis"),
]

DEPARTMENTS = {
    # dept code -> (portfolio group sub-account id, department name)
    "PSY": (216, "Psychology"), "HST": (213, "History"), "THE": (214, "Theology"),
    "PHL": (214, "Philosophy"), "BIO": (215, "Biology"), "CHM": (215, "Chemistry"),
    "MTH": (215, "Mathematics"), "ENG": (213, "English"), "BUS": (216, "Business"),
    "ACC": (216, "Accounting"), "NUR": (216, "Nursing"), "EDU": (216, "Education"),
    "COM": (213, "Communication Arts"), "CSC": (215, "Computer Science"), "CAT": (214, "Catechetics"),
}

ONENOTE_LTI = "https://www.onenote.com/lti/classnotebook/launch"
OFFICE_LTI = "https://office365lti.microsoft.com/lti/launch"
OFFICE_ASSIGNMENT_LTI = "https://office365lti.microsoft.com/lti/office365/assignment"
LIBRARY_LINKS = [
    "https://proxy.opal-libraries.example.org/login?url=https://search.ebscohost.com/demo",
    "https://ohiolink.example.edu/ebooks/demo-title",
    "https://cat.opal-libraries.example.org/record/12345",
]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Term:
    id: int
    name: str
    sis_code: str            # the 6-digit code at the start of SIS course IDs
    start: datetime | None
    end: datetime | None

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "sis_term_id": self.sis_code or None,
            "start_at": _iso(self.start) if self.start else None,
            "end_at": _iso(self.end) if self.end else None,
            "workflow_state": "active",
        }


@dataclass
class CourseContent:
    """Everything inside one course, generated on first access."""

    tabs: list[dict] = field(default_factory=list)
    modules: list[dict] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    assignments: list[dict] = field(default_factory=list)
    assignment_groups: list[dict] = field(default_factory=list)
    discussions: list[dict] = field(default_factory=list)
    announcements: list[dict] = field(default_factory=list)
    classic_quizzes: list[dict] = field(default_factory=list)
    new_quizzes: list[dict] = field(default_factory=list)
    new_quiz_items: dict[int, list[dict]] = field(default_factory=dict)
    quiz_submissions: dict[int, list[dict]] = field(default_factory=dict)        # classic quiz id
    submissions: dict[int, list[dict]] = field(default_factory=dict)             # assignment id
    participants: dict[int, list[dict]] = field(default_factory=dict)            # new quiz assignment id


class World:
    """One fake Canvas instance. Build it once; tools may change it in memory."""

    def __init__(self, seed: int = 2026) -> None:
        self.rng = random.Random(seed)
        self._next_id = 50_000
        self.accounts: list[dict] = []
        self.terms: list[Term] = []
        self.users: dict[int, dict] = {}
        self.logins: dict[int, list[dict]] = {}
        self.courses: dict[int, dict] = {}
        self.enrollments: list[dict] = []
        self._content: dict[int, CourseContent] = {}
        self.accommodated: dict[int, dict] = {}   # user id -> {"extra_time": 1.5, ...}
        self.uploaded_files: dict[int, dict] = {}

        self._build_accounts()
        self._build_terms()
        self._build_people()
        self._build_courses()
        self._load_accommodations_sample()

    # ------------------------------------------------------------------ ids

    def new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    # ------------------------------------------------------------- accounts

    def _build_accounts(self) -> None:
        def acct(id_, name, parent):
            self.accounts.append({"id": id_, "name": name, "parent_account_id": parent,
                                  "root_account_id": None if parent is None else ROOT_ACCOUNT_ID,
                                  "workflow_state": "active"})
        acct(ROOT_ACCOUNT_ID, "Demo University", None)
        acct(200, "Academic Courses", ROOT_ACCOUNT_ID)
        acct(204, "Student Organizations", ROOT_ACCOUNT_ID)
        acct(212, "Faculty Portfolios", ROOT_ACCOUNT_ID)
        acct(213, "HSS Portfolios", 212)
        acct(214, "Theology and Philosophy Portfolios", 212)
        acct(215, "Natural and Applied Science Portfolios", 212)
        acct(216, "Professional Programs Portfolios", 212)
        for i, (code, (group, name)) in enumerate(sorted(DEPARTMENTS.items())):
            acct(230 + i, f"{name} Portfolios", group)
        acct(362, "Faculty Awards Review", ROOT_ACCOUNT_ID)
        acct(368, "Tenure and Promotion Review", ROOT_ACCOUNT_ID)

    def department_account(self, dept: str) -> int:
        name = f"{DEPARTMENTS[dept][1]} Portfolios"
        return next(a["id"] for a in self.accounts if a["name"] == name)

    def account_and_descendants(self, account_id: int) -> set[int]:
        found = {account_id}
        changed = True
        while changed:
            changed = False
            for a in self.accounts:
                if a["parent_account_id"] in found and a["id"] not in found:
                    found.add(a["id"])
                    changed = True
        return found

    # ---------------------------------------------------------------- terms

    def _build_terms(self) -> None:
        d = lambda y, m, day: datetime(y, m, day, 4, 0, tzinfo=timezone.utc)
        self.terms = [
            Term(1, "Default Term", "", None, None),
            Term(117, "Spring 2026", "202520", d(2026, 1, 12), d(2026, 5, 8)),
            Term(118, "Summer 2026", "202530", d(2026, 5, 4), d(2026, 8, 7)),
            Term(121, "Fall 2026", "202610", d(2026, 8, 24), d(2026, 12, 18)),
            Term(122, "Spring 2027", "202620", d(2027, 1, 11), d(2027, 5, 7)),
            Term(123, "Summer 2027", "202630", d(2027, 5, 3), d(2027, 8, 6)),
        ]

    def term(self, term_id: int) -> Term | None:
        return next((t for t in self.terms if t.id == term_id), None)

    # --------------------------------------------------------------- people

    def _add_user(self, name: str, *, login: str, sis: str | None, email: str,
                  user_id: int | None = None, last_login: str | None = None) -> dict:
        first, _, last = name.partition(" ")
        uid = user_id or self.new_id()
        user = {
            "id": uid, "name": name, "short_name": name, "sortable_name": f"{last}, {first}",
            "first_name": first, "last_name": last, "sis_user_id": sis, "login_id": login,
            "email": email, "primary_email": email, "last_login": last_login,
            "avatar_url": f"{BASE_URL}/images/messages/avatar-50.png", "created_at": "2024-08-01T12:00:00Z",
        }
        self.users[uid] = user
        self.logins[uid] = [{"id": uid + 7, "user_id": uid, "unique_id": login,
                             "sis_user_id": sis, "account_id": ROOT_ACCOUNT_ID}]
        return user

    def _unique_name(self, used: set[str]) -> str:
        while True:
            name = f"{self.rng.choice(FIRST_NAMES)} {self.rng.choice(LAST_NAMES)}"
            if name not in used:
                used.add(name)
                return name

    def _build_people(self) -> None:
        used: set[str] = set()
        self.faculty: list[dict] = []
        self.faculty_dept: dict[int, str] = {}
        depts = sorted(DEPARTMENTS)
        for i in range(20):
            name = self._unique_name(used)
            first, _, last = name.partition(" ")
            login = (first[0] + last).lower()
            user = self._add_user(name, login=login, sis=f"8{100000 + i * 37:06d}",
                                  email=f"{login}@demo.edu", last_login="2026-11-28T15:20:00Z")
            self.faculty.append(user)
            self.faculty_dept[user["id"]] = depts[i % len(depts)]

        self.students: list[dict] = []
        for i in range(160):
            name = self._unique_name(used)
            first, _, last = name.partition(" ")
            login = f"{first[0]}{last}{i % 1000:03d}".lower()
            user = self._add_user(name, login=login, sis=f"{2400000 + i * 13}",
                                  email=f"{login}@student.demo.edu",
                                  last_login=_iso(datetime(2026, 11, 1, tzinfo=timezone.utc)
                                                  + timedelta(hours=self.rng.randint(0, 700))))
            self.students.append(user)
        # ~1 in 8 students has approved testing accommodations.
        for s in self.rng.sample(self.students, 20):
            self.accommodated[s["id"]] = {
                "extra_time": self.rng.choice([1.5, 1.5, 2.0]),
                "split_test": self.rng.random() < 0.3,
                "spell_check": self.rng.random() < 0.3,
            }

        # Accounts with no SIS ID: what Users Without SIS ID exists to find.
        self._add_user("Guest Speaker", login="guest.speaker", sis=None, email="guest.speaker@example.org")
        self._add_user("Test Student", login="teststudent", sis=None, email="test.student@demo.edu")
        self._add_user("Library Visitor", login="libvisitor", sis=None, email="visitor@example.org",
                       last_login="2026-10-02T13:00:00Z")
        legacy = self._add_user("Pat Legacy", login="plegacy", sis=None, email="plegacy@demo.edu")
        # Canvas hides the SIS ID on the user record but a login still has one: the
        # "verify via logins" step should catch this one.
        self.logins[legacy["id"]][0]["sis_user_id"] = "2399999"

    # -------------------------------------------------------------- courses

    def _add_course(self, *, term: Term | None, account_id: int, sis: str | None, code: str,
                    name: str, state: str = "available", course_id: int | None = None) -> dict:
        cid = course_id or self.new_id()
        course = {
            "id": cid, "name": name, "course_code": code, "sis_course_id": sis,
            "account_id": account_id, "root_account_id": ROOT_ACCOUNT_ID,
            "enrollment_term_id": term.id if term else 1, "workflow_state": state,
            "uuid": f"demo{cid:08d}", "start_at": _iso(term.start) if term and term.start else None,
            "end_at": _iso(term.end) if term and term.end else None,
            "default_view": "modules", "is_public": False, "time_zone": "America/New_York",
            "html_url": f"{BASE_URL}/courses/{cid}",
        }
        self.courses[cid] = course
        return course

    def _enroll(self, course: dict, user: dict, type_: str, *, state: str = "active",
                last_activity: str | None = None, score: float | None = None) -> dict:
        role = type_
        e = {
            "id": self.new_id(), "course_id": course["id"], "user_id": user["id"], "type": type_,
            "role": role, "enrollment_state": state, "course_section_id": course["id"] + 900_000,
            "sis_course_id": course.get("sis_course_id"), "sis_user_id": user.get("sis_user_id"),
            "sis_section_id": course.get("sis_course_id"),
            "last_activity_at": last_activity, "created_at": "2026-08-01T12:00:00Z",
            "updated_at": "2026-09-14T12:00:00Z" if state == "inactive" else "2026-08-01T12:00:00Z",
            "html_url": f"{BASE_URL}/courses/{course['id']}/users/{user['id']}",
            "user": {k: user.get(k) for k in ("id", "name", "sortable_name", "short_name", "sis_user_id", "login_id")},
        }
        if type_ == "StudentEnrollment":
            e["grades"] = {"current_score": score, "final_score": score,
                           "html_url": f"{BASE_URL}/courses/{course['id']}/grades/{user['id']}"}
        self.enrollments.append(e)
        return e

    def _section_plan(self, term: Term) -> list[tuple[str, str, int, str]]:
        """(prefix, suffix, catalog index, kind) for every course section in a term."""
        plan: list[tuple[str, str, int, str]] = []
        if term.id in (121, 122):
            for i in range(18):                     # every undergrad course, on ground
                plan.append(("", "A", i, "ground"))
            for i in (0, 2, 5, 7, 11, 13, 18, 19, 20, 21):   # online sections, incl. grad
                plan.append(("", "OL-A", i, "online"))
            for i in (0, 12, 16):                   # online session 2
                plan.append(("", "OL-2A", i, "online"))
            plan += [("GA", "GA", 5, "ground"), ("GA", "GA", 2, "ground"), ("B2", "OL-A", 19, "online")]
        if term.id == 122:
            for i in (9, 11, 0, 3):                 # GK dual-enrollment sections
                plan.append(("", "GK", i, "gk"))
        if term.id == 118:
            plan += [("GT", "OL-A", 18, "online"), ("GM", "OL-A", 19, "online"), ("U1", "A", 1, "ground"),
                     ("UL", "A", 9, "ground"), ("", "A", 10, "ground"), ("", "OL-2A", 12, "online"),
                     ("GT", "T1-A", 21, "ground"), ("O2", "OL-A", 4, "online")]
        if term.id == 123:
            plan += [("GT", "OL-A", 18, "online"), ("", "A", 10, "ground")]
        return plan

    def _build_courses(self) -> None:
        for term in self.terms:
            for prefix, suffix, idx, kind in self._section_plan(term):
                dept, num, title = CATALOG[idx]
                sis = f"{term.sis_code}{prefix}-{dept}-{num}-{suffix}"
                code = f"{dept}-{num}-{suffix}"
                name = title + (" (GK)" if kind == "gk" else "") + (" (Online)" if kind == "online" else "")
                # Next term's courses are mostly not published yet.
                state = "unpublished" if term.id in (122, 123) and self.rng.random() < 0.6 else "available"
                course = self._add_course(term=term, account_id=200, sis=sis, code=code, name=name, state=state)
                course["_kind"] = kind
                self._staff_course(course, term, dept, kind)
        # One empty course per active term: nothing to publish, no students.
        for term_id in (121, 122):
            term = self.term(term_id)
            self._add_course(term=term, account_id=200, sis=f"{term.sis_code}-IND-499-A",
                             code="IND-499-A", name="Independent Study (placeholder)", state="unpublished")
        # Student organizations live in their own sub-account, outside any term.
        for name in ("Campus Ministry", "Student Government", "Chess Club", "Nursing Student Association"):
            slug = name.upper().replace(" ", "-")[:12]
            course = self._add_course(term=None, account_id=204, sis=f"ORG-{slug}", code=f"ORG-{slug}", name=name)
            course["_kind"] = "org"
            for s in self.rng.sample(self.students, 12):
                state = "inactive" if self.rng.random() < 0.25 else "active"
                self._enroll(course, s, "StudentEnrollment", state=state)
        # Faculty portfolios: one per faculty member, in their department's sub-account.
        for f in self.faculty:
            dept = self.faculty_dept[f["id"]]
            login = f["login_id"].upper()
            course = self._add_course(term=None, account_id=self.department_account(dept),
                                      sis=None, code=f"P-{login}-PORT", name=f"{f['name']} Portfolio")
            course["_kind"] = "portfolio"
            self._enroll(course, f, "TeacherEnrollment")

    def _staff_course(self, course: dict, term: Term, dept: str, kind: str) -> None:
        dept_faculty = [f for f in self.faculty if self.faculty_dept[f["id"]] == dept] or self.faculty
        teacher = self.rng.choice(dept_faculty)
        self._enroll(course, teacher, "TeacherEnrollment")
        size = {"ground": (8, 22), "online": (6, 16), "gk": (6, 12)}[kind]
        roster = self.rng.sample(self.students, self.rng.randint(*size))
        term_started = term.start and term.start < datetime(2026, 12, 1, tzinfo=timezone.utc)
        for s in roster:
            state = "inactive" if self.rng.random() < 0.06 else "active"
            last = None
            if term_started and self.rng.random() > 0.08:
                last = _iso(term.start + timedelta(days=self.rng.randint(1, 95), hours=self.rng.randint(8, 22)))
            if kind == "gk" and self.rng.random() > 0.55:
                # GK Student Activity looks for students who never opened the course.
                last = _iso(datetime(2027, 1, 12, tzinfo=timezone.utc) + timedelta(days=self.rng.randint(0, 6)))
            score = round(self.rng.uniform(52, 99), 1) if term_started else None
            self._enroll(course, s, "StudentEnrollment", state=state, last_activity=last, score=score)

    # ------------------------------------------------------------- lookups

    def course_enrollments(self, course_id: int) -> list[dict]:
        return [e for e in self.enrollments if e["course_id"] == course_id and e["enrollment_state"] != "deleted"]

    def students_in(self, course_id: int, *, active_only: bool = True) -> list[dict]:
        out = []
        for e in self.course_enrollments(course_id):
            if e["type"] != "StudentEnrollment":
                continue
            if active_only and e["enrollment_state"] != "active":
                continue
            out.append(self.users[e["user_id"]])
        return out

    def teachers_of(self, course_id: int) -> list[dict]:
        return [self.users[e["user_id"]] for e in self.course_enrollments(course_id)
                if e["type"] == "TeacherEnrollment"]

    def course_api(self, course: dict, include: set[str] = frozenset()) -> dict:
        data = {k: v for k, v in course.items() if not k.startswith("_")}
        if "total_students" in include:
            data["total_students"] = len(self.students_in(course["id"]))
        if "teachers" in include:
            data["teachers"] = [{"id": t["id"], "display_name": t["name"],
                                 "html_url": f"{BASE_URL}/courses/{course['id']}/users/{t['id']}"}
                                for t in self.teachers_of(course["id"])]
        if "term" in include:
            term = self.term(course["enrollment_term_id"])
            data["term"] = term.to_api() if term else None
        return data

    # ------------------------------------------------------------- content

    def content(self, course_id: int) -> CourseContent:
        if course_id not in self._content:
            self._content[course_id] = self._generate_content(self.courses[course_id])
        return self._content[course_id]

    def _generate_content(self, course: dict) -> CourseContent:
        rng = random.Random(course["id"])
        cid = course["id"]
        c = CourseContent()
        kind = course.get("_kind", "ground")
        term = self.term(course["enrollment_term_id"])
        start = (term.start if term and term.start else datetime(2026, 8, 24, tzinfo=timezone.utc))
        url = f"{BASE_URL}/courses/{cid}"
        nid = self.new_id

        respondus = kind in ("ground", "online") and rng.random() < 0.5
        uses_onenote = rng.random() < 0.15
        uses_office = rng.random() < 0.12
        uses_clarity = kind in ("ground", "online") and rng.random() < 0.25
        library = rng.random() < 0.35

        # Tabs
        labels = ["Home", "Announcements", "Assignments", "Discussions", "Grades", "People",
                  "Pages", "Files", "Syllabus", "Quizzes", "Modules"]
        for pos, label in enumerate(labels, 1):
            tab = {"id": label.lower(), "label": label, "type": "internal", "position": pos,
                   "visibility": "admins" if label == "Files" else "public", "html_url": f"{url}/{label.lower()}"}
            if label in ("Pages", "Files") and rng.random() < 0.4:
                tab["hidden"] = True
            c.tabs.append(tab)
        extras = [("Zoom", rng.random() < 0.4), ("LockDown Browser", respondus and rng.random() < 0.8),
                  ("Class Notebook", uses_onenote), ("Office 365", uses_office),
                  ("Library Research Guides", library), ("Panopto Video", rng.random() < 0.3)]
        for label, present in extras:
            if not present:
                continue
            tool_id = nid()
            tab = {"id": f"context_external_tool_{tool_id}", "label": label, "type": "external",
                   "position": len(c.tabs) + 1, "visibility": "public",
                   "html_url": f"{url}/external_tools/{tool_id}"}
            if rng.random() < 0.15:
                tab["hidden"] = True
                tab["visibility"] = "admins"
            c.tabs.append(tab)

        # Assignment groups and assignments
        groups = [("Assignments", 40), ("Discussions", 20), ("Exams", 40)]
        for gname, weight in groups:
            c.assignment_groups.append({"id": nid(), "name": gname, "group_weight": weight,
                                        "position": len(c.assignment_groups) + 1, "assignments": []})
        g_assign, g_disc, g_exam = c.assignment_groups

        def add_assignment(name, group, *, types, points=100, week=1, extra=None):
            due = start + timedelta(weeks=week, hours=23, minutes=59)
            aid = nid()
            a = {"id": aid, "course_id": cid, "name": name, "points_possible": points,
                 "due_at": _iso(due), "unlock_at": None, "lock_at": None,
                 "submission_types": types, "allowed_extensions": [], "published": True,
                 "assignment_group_id": group["id"], "position": len(c.assignments) + 1,
                 "html_url": f"{url}/assignments/{aid}", "has_overrides": False,
                 "only_visible_to_overrides": False,
                 "description": f"<p>Instructions for {name}.</p>"}
            a.update(extra or {})
            c.assignments.append(a)
            group["assignments"].append({"id": aid, "name": name, "points_possible": points})
            return a

        add_assignment("Syllabus Quiz Reflection", g_assign, types=["online_text_entry"], points=10, week=1)
        add_assignment("Research Paper", g_assign, types=["online_upload"], week=9,
                               extra={"allowed_extensions": ["pdf", "docx"],
                                      "description": "<p>Submit your paper as a PDF. Sources: "
                                                     + (f'<a href="{LIBRARY_LINKS[0]}">library database</a>'
                                                        if library else "the course readings") + "</p>"})
        add_assignment("Reading Response 1", g_assign, types=["online_upload"], points=20, week=3,
                       extra={"allowed_extensions": ["docx"]})
        add_assignment("Week 2 Discussion", g_disc, types=["discussion_topic"], points=15, week=2)
        if uses_clarity:
            add_assignment("Draft with Turnitin Clarity", g_assign, types=["external_tool"], week=6,
                           extra={"external_tool_tag_attributes": {
                               "url": rng.choice([CLARITY_WRITING_URL, CLARITY_STANDARD_URL]),
                               "new_tab": False}})
        if uses_office:
            add_assignment("Collaborative Report (Office 365)", g_assign, types=["external_tool"], week=7,
                           extra={"external_tool_tag_attributes": {"url": OFFICE_ASSIGNMENT_LTI}})
        if uses_onenote:
            add_assignment("Lab Notebook (OneNote)", g_assign, types=["external_tool"], week=5,
                           extra={"external_tool_tag_attributes": {"url": ONENOTE_LTI + "?assignment=1"}})

        students = self.students_in(cid, active_only=False)

        # Classic quizzes (with matching assignments) and New Quizzes.
        exam_titles = (["Test out LockDown Browser", "Midterm Exam (Respondus LockDown Browser)"]
                       if respondus else ["Chapter 1 Quiz", "Midterm Exam"])
        for week, title in zip((2, 7), exam_titles):
            qid = nid()
            a = add_assignment(title, g_exam, types=["online_quiz"], week=week,
                               extra={"quiz_id": qid, "is_quiz_assignment": True})
            a["lock_at"] = _iso(datetime.fromisoformat(a["due_at"][:-1]).replace(tzinfo=timezone.utc) + timedelta(days=2))
            quiz = {"id": qid, "title": title, "quiz_type": "assignment", "assignment_id": a["id"],
                    "time_limit": 60 if "Midterm" in title else 15, "allowed_attempts": 1,
                    "due_at": a["due_at"], "lock_at": a["lock_at"], "unlock_at": None,
                    "only_visible_to_overrides": False, "published": True,
                    "html_url": f"{url}/quizzes/{qid}", "description": f"<p>{title}</p>",
                    "all_dates": [{"due_at": a["due_at"], "lock_at": a["lock_at"], "unlock_at": None, "base": True}]}
            c.classic_quizzes.append(quiz)
            subs = []
            for s in students:
                acc = self.accommodated.get(s["id"])
                extra_time = None
                if acc and quiz["time_limit"] and rng.random() < 0.75:   # some accommodations are missing
                    extra_time = int(quiz["time_limit"] * (acc["extra_time"] - 1))
                subs.append({"id": nid(), "quiz_id": qid, "user_id": s["id"], "submission_id": nid(),
                             "attempt": 1, "extra_attempts": None, "extra_time": extra_time,
                             "workflow_state": "complete", "started_at": a["due_at"],
                             "finished_at": a["due_at"], "time_spent": 1800})
            c.quiz_submissions[qid] = subs
            self._add_extensions(rng, a, students)

        if kind in ("ground", "online"):
            title = "Final Exam (New Quizzes)"
            a = add_assignment(title, g_exam, types=["external_tool"], week=15,
                               extra={"is_quiz_lti_assignment": True,
                                      "external_tool_tag_attributes": {"url": f"{NEW_QUIZ_LTI_URL}/lti/launch"}})
            c.new_quizzes.append({"id": str(a["id"]), "title": title, "instructions": "<p>Final exam.</p>",
                                  "due_at": a["due_at"], "lock_at": None, "unlock_at": None,
                                  "points_possible": 100, "published": True, "grading_type": "points",
                                  "assignment_group_id": g_exam["id"],
                                  "quiz_settings": {"has_time_limit": True, "session_time_limit_in_seconds": 7200,
                                                    "multiple_attempts": {"multiple_attempts_enabled": False}}})
            c.new_quiz_items[a["id"]] = [self._essay_item(nid(), pos, rng.random() < 0.5) for pos in (1, 2)]
            active = self.students_in(cid)   # New Quiz participants are the current roster
            c.participants[a["id"]] = self._participants(rng, active, a["id"])
            self._add_extensions(rng, a, students)

        # Submissions for every assignment (used by activity reports and Upload Blank Submissions).
        for a in c.assignments:
            subs = []
            due = datetime.fromisoformat(a["due_at"][:-1]).replace(tzinfo=timezone.utc)
            past_due = due < datetime(2026, 12, 1, tzinfo=timezone.utc)
            for s in students:
                submitted = past_due and rng.random() < 0.85
                late = submitted and rng.random() < 0.12
                subs.append({"id": nid(), "assignment_id": a["id"], "user_id": s["id"],
                             "workflow_state": "graded" if submitted else "unsubmitted",
                             "submitted_at": _iso(due - timedelta(hours=rng.randint(1, 48)) + (timedelta(days=2) if late else timedelta())) if submitted else None,
                             "late": late, "missing": past_due and not submitted,
                             "score": round(rng.uniform(0.55, 1.0) * (a["points_possible"] or 0), 1) if submitted else None,
                             "attempt": 1 if submitted else None, "excused": False})
            c.submissions[a["id"]] = subs

        # Modules
        week_items: list[list[dict]] = [[] for _ in range(4)]
        for i, a in enumerate(c.assignments):
            week_items[i % 4].append({"type": "Assignment", "title": a["name"], "content_id": a["id"],
                                      "html_url": a["html_url"]})
        if library:
            week_items[0].append({"type": "ExternalUrl", "title": "Library Databases",
                                  "external_url": rng.choice(LIBRARY_LINKS)})
        if respondus:
            week_items[0].append({"type": "ExternalUrl", "title": "Lockdown Browser Download",
                                  "external_url": "https://download.respondus.com/lockdown/download.php?id=demo"})
        if uses_onenote:
            week_items[1].append({"type": "ExternalTool", "title": "Class Notebook", "external_url": ONENOTE_LTI})
        if uses_office:
            week_items[2].append({"type": "ExternalTool", "title": "Office 365 Files", "external_url": OFFICE_LTI})
        for w, items in enumerate(week_items, 1):
            mid = nid()
            module = {"id": mid, "name": f"Week {w}", "position": w, "published": True,
                      "items_count": len(items), "items": []}
            for pos, item in enumerate(items, 1):
                module["items"].append({"id": nid(), "module_id": mid, "position": pos, "indent": 0,
                                        "html_url": item.get("html_url") or f"{url}/modules/items/{mid}{pos}",
                                        **item})
            c.modules.append(module)

        # Pages, files, discussions, announcements
        def page(title, body):
            pid = nid()
            c.pages.append({"page_id": pid, "url": title.lower().replace(" ", "-"), "title": title,
                            "body": body, "published": True, "html_url": f"{url}/pages/{pid}",
                            "updated_at": _iso(start)})
        page("Course Overview", "<p>Welcome! Office hours are on the syllabus.</p>")
        page("Research Help", "<p>Start with the <a href=\"" + (LIBRARY_LINKS[1] if library else "https://library.demo.edu")
             + "\">library e-books</a>.</p>")
        if respondus:
            page("Lockdown Browser Download Instructions", "<p>Install LockDown Browser before the midterm.</p>")
            page("Lockdown Browser Video", "<p>Watch this short video.</p>")
            for fname in ("LockDown Browser Quick Start Guide Classic.pdf", "LockDown Browser QuickStart Guide-New Quizzes.pdf"):
                fid = nid()
                c.files.append({"id": fid, "display_name": fname, "filename": fname.replace(" ", "+"),
                                "url": f"{BASE_URL}/files/{fid}/download", "size": 245_000,
                                "content-type": "application/pdf"})
        fid = nid()
        c.files.append({"id": fid, "display_name": "Syllabus.pdf", "filename": "Syllabus.pdf",
                        "url": f"{BASE_URL}/files/{fid}/download", "size": 98_000, "content-type": "application/pdf"})
        for title in ("Introduce Yourself", "Week 2 Discussion"):
            did = nid()
            c.discussions.append({"id": did, "title": title, "message": f"<p>{title}: reply to two classmates.</p>",
                                  "html_url": f"{url}/discussion_topics/{did}", "published": True})
        aid = nid()
        msg = "<p>Welcome to the course!</p>" + (
            f'<p>The library moved: <a href="{LIBRARY_LINKS[2]}">new catalog</a>.</p>' if library else "")
        c.announcements.append({"id": aid, "title": "Welcome", "message": msg, "context_code": f"course_{cid}",
                                "html_url": f"{url}/discussion_topics/{aid}", "posted_at": _iso(start)})
        return c

    def _add_extensions(self, rng: random.Random, assignment: dict, students: list[dict]) -> None:
        """Give one or two students a later due date on some quizzes (the Extensions report finds these)."""
        if not students or rng.random() > 0.45:
            return
        due = datetime.fromisoformat(assignment["due_at"][:-1]).replace(tzinfo=timezone.utc)
        overrides = []
        for s in rng.sample(students, min(len(students), rng.randint(1, 2))):
            overrides.append({"id": self.new_id(), "assignment_id": assignment["id"], "student_ids": [s["id"]],
                              "title": "1 student", "due_at": _iso(due + timedelta(days=rng.choice([2, 3, 7]))),
                              "lock_at": None})
        assignment["overrides"] = overrides
        assignment["has_overrides"] = True

    @staticmethod
    def _essay_item(item_id: int, position: int, spell_check: bool) -> dict:
        return {"id": str(item_id), "position": position, "points_possible": 50, "entry_type": "Item",
                "status": "mutable", "properties": {},
                "entry": {"title": f"Essay {position}", "item_body": f"<p>Sample essay question {position}.</p>",
                          "interaction_type_slug": "essay", "scoring_algorithm": "None",
                          "interaction_data": {"rce": True, "essay": None, "word_count": True,
                                               "spell_check": spell_check, "word_limit_enabled": False},
                          "properties": {}, "scoring_data": {"value": ""}, "calculator_type": "none"}}

    def _participants(self, rng: random.Random, students: list[dict], assignment_id: int) -> list[dict]:
        """New Quiz LTI participants: where New Quizzes keep per-student extra time."""
        out = []
        for s in students:
            acc = self.accommodated.get(s["id"])
            multiplier = acc["extra_time"] if acc and rng.random() < 0.7 else None
            session_id = str(self.new_id())
            out.append({
                "id": str(self.new_id()), "assignment_id": str(assignment_id), "user_id": str(s["id"] + 3_000_000),
                "user": {"full_name": s["name"], "avatar_image_url": s["avatar_url"], "html_url": None},
                "enrollment": {"timer_multiplier_enabled": bool(multiplier), "timer_multiplier_value": multiplier,
                               "extra_time_enabled": None, "extra_time_in_seconds": None, "disable_timer": None,
                               "increase_time_allowance": None, "reduce_choices_enabled": None},
                "extra_attempts": 0, "disable_timer": None, "extra_time_enabled": None,
                "extra_time_in_seconds": None, "reduce_choices_enabled": None,
                "participant_sessions": [{"id": session_id, "participant_id": None, "status": "graded",
                                          "user_id": str(s["id"] + 3_000_000), "submitted_at": None}],
            })
        return out

    # ----------------------------------------- the Accommodations Audit sample

    def _load_accommodations_sample(self) -> None:
        """
        Serve the anonymized Accommodations Audit dumps as real courses in
        Spring 2026, so that tool runs its New Quiz and Classic Quiz code
        on the same response shapes it was built against.
        """
        if not _ACCOMMODATIONS_DUMPS.is_dir():
            return
        load = lambda name: json.loads((_ACCOMMODATIONS_DUMPS / name).read_text(encoding="utf-8"))
        term = self.term(117)
        for raw in load("courses.json"):
            course = self._add_course(term=term, account_id=200, sis=raw.get("sis_course_id"),
                                      code=raw.get("course_code") or "", name=raw.get("name") or "",
                                      course_id=int(raw["id"]))
            course["_kind"] = "gk" if (raw.get("sis_course_id") or "").endswith("-GK") else "sample"

        cid = 12977
        classic = load("classic_quizzes.json")
        classic_subs = load("classic_submissions.json")["quiz_submissions"]
        new_quizzes = load("new_quizzes.json")
        new_subs = load("new_submissions.json")
        participants = load("participants.json")
        items = load("new_items.json")

        # The roster: everyone who submitted anything, named after their New Quiz
        # participant record when a session links the two.
        session_name = {sess["id"]: p["user"]["full_name"] for p in participants for sess in p["participant_sessions"]}
        used = {u["name"] for u in self.users.values()} | set(session_name.values())
        names: dict[int, str] = {}
        for s in new_subs:
            url = s.get("external_tool_url") or ""
            sid = url.split("participant_session_id=")[1].split("&")[0] if "participant_session_id=" in url else None
            if sid in session_name:
                names[int(s["user_id"])] = session_name[sid]
        user_ids = {int(s["user_id"]) for s in classic_subs + new_subs}
        unnamed_participants = sorted(set(session_name.values()) - set(names.values()))
        course = self.courses[cid]
        for uid in sorted(user_ids):
            name = names.get(uid) or (unnamed_participants.pop() if unnamed_participants else self._unique_name(used))
            first, _, last = name.partition(" ")
            login = f"{first[0]}{last}".lower() + str(uid)[-3:]
            if uid not in self.users:
                self._add_user(name, login=login, sis=f"{2300000 + uid}", email=f"{login}@student.demo.edu", user_id=uid)
            self._enroll(course, self.users[uid], "StudentEnrollment",
                         last_activity="2026-03-02T15:00:00Z", score=round(self.rng.uniform(70, 98), 1))
        for name in unnamed_participants:      # participants who never submitted
            first, _, last = name.partition(" ")
            user = self._add_user(name, login=f"{first[0]}{last}".lower(), sis=f"{2350000 + len(self.users)}",
                                  email=f"{first[0]}{last}@student.demo.edu".lower())
            self._enroll(course, user, "StudentEnrollment", last_activity="2026-02-10T15:00:00Z", score=81.0)
        self._enroll(course, self.faculty[0], "TeacherEnrollment")
        for other in (c for c in self.courses.values() if c.get("_kind") == "gk" and c["enrollment_term_id"] == 117):
            self._staff_course(other, term, other["course_code"].split("-")[0], "gk")

        c = CourseContent()
        c.tabs = [{"id": "home", "label": "Home", "type": "internal", "visibility": "public", "position": 1},
                  {"id": "quizzes", "label": "Quizzes", "type": "internal", "visibility": "public", "position": 2}]
        group_id = self.new_id()
        c.assignment_groups = [{"id": group_id, "name": "Tests", "group_weight": 100, "assignments": []}]
        for q in classic:
            q["only_visible_to_overrides"] = bool(q.get("only_visible_to_overrides"))
            c.classic_quizzes.append(q)
            c.assignments.append({"id": q["assignment_id"], "course_id": cid, "name": q["title"],
                                  "quiz_id": q["id"], "is_quiz_assignment": True, "submission_types": ["online_quiz"],
                                  "due_at": q.get("due_at"), "lock_at": q.get("lock_at"), "unlock_at": q.get("unlock_at"),
                                  "points_possible": q.get("points_possible") or 50, "published": True,
                                  "only_visible_to_overrides": False, "assignment_group_id": group_id,
                                  "html_url": q.get("html_url"), "has_overrides": False})
            c.quiz_submissions[q["id"]] = [s for s in classic_subs if int(s["quiz_id"]) == int(q["id"])]
        for q in new_quizzes:
            aid = int(q["id"])
            c.new_quizzes.append(q)
            c.assignments.append({"id": aid, "course_id": cid, "name": q["title"], "is_quiz_lti_assignment": True,
                                  "submission_types": ["external_tool"], "due_at": q.get("due_at"),
                                  "lock_at": q.get("lock_at"), "unlock_at": q.get("unlock_at"),
                                  "points_possible": q.get("points_possible") or 0, "published": True,
                                  "only_visible_to_overrides": False, "assignment_group_id": group_id,
                                  "external_tool_tag_attributes": {"url": f"{NEW_QUIZ_LTI_URL}/lti/launch"},
                                  "html_url": f"{BASE_URL}/courses/{cid}/assignments/{aid}", "has_overrides": False})
            c.submissions[aid] = [s for s in new_subs if int(s["assignment_id"]) == aid]
            c.new_quiz_items[aid] = items if aid == 189437 else []
            c.participants[aid] = participants if aid == 189437 else []
        c.assignment_groups[0]["assignments"] = [{"id": a["id"], "name": a["name"],
                                                  "points_possible": a["points_possible"]} for a in c.assignments]
        # One student-specific extension, so the Extensions report has a finding here too.
        first_new = next(a for a in c.assignments if a["id"] == 189437)
        if first_new.get("due_at") and new_subs:
            due = datetime.fromisoformat(first_new["due_at"].replace("Z", "+00:00"))
            first_new["overrides"] = [{"id": self.new_id(), "assignment_id": 189437,
                                       "student_ids": [int(new_subs[0]["user_id"])], "title": "1 student",
                                       "due_at": _iso(due + timedelta(days=4))}]
            first_new["has_overrides"] = True
        self._content[cid] = c
        # Students in the sample course with New Quiz extra time count as accommodated.
        for p in participants:
            if p["enrollment"].get("timer_multiplier_value"):
                uid = next((u for u, n in names.items() if n == p["user"]["full_name"]), None)
                if uid:
                    self.accommodated[uid] = {"extra_time": float(p["enrollment"]["timer_multiplier_value"]),
                                              "split_test": False, "spell_check": False}
