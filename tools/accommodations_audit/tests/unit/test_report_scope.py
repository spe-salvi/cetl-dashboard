"""Report-scoped planning and per-search comparison scoping (offline)."""

import pytest

from tools.accommodations_audit.gold_standard import ApprovedAccommodation
from tools.accommodations_audit.models.canvas import Course
from tools.accommodations_audit.planner import StepKind
from tools.accommodations_audit.repos.base import AccommodationType
from tools.accommodations_audit.report_scope import (
    MODE_COURSE, MODE_REPORT, MODE_TERM, MODE_USER,
    build_comparison, build_report_plan, scope_records,
)


def rec(student, course_key, atype=AccommodationType.EXTRA_TIME, request_id=None):
    """An approved report record for *student* in *course_key*."""
    return ApprovedAccommodation(
        request_id=request_id or f"R-{student}-{course_key}",
        student_id=student, last_name="L", first_name=student, email=None,
        semester_requested=None, nonacademic=False, course_raw=None,
        course_key=course_key, instructor=None, campus=None,
        accommodation_raw="Extended Test Time 2x", accommodation_type=atype,
        approved_at=None,
    )


def row(sis_user, user_id, sis_course, has=True, quiz_id=10, atype="extra_time"):
    """One serialised audit row for a student in a Canvas course."""
    return {
        "course_id": 1, "quiz_id": quiz_id, "user_id": user_id, "item_id": None,
        "engine": "new", "accommodation_type": atype, "has_accommodation": has,
        "details": {}, "sis_course_id": sis_course, "sis_user_id": sis_user,
        "course_name": "C", "quiz_title": "Q", "user_name": f"User {sis_user}",
    }


class FakeRepo:
    """Repo stand-in that only lists a fixed set of courses and records the calls."""
    def __init__(self, courses):
        """Remember the courses to return."""
        self._courses = courses
        self.calls = []

    async def list_courses(self, *, term_id, engine):
        """Record the call and return the fixed courses."""
        self.calls.append((term_id, engine))
        return self._courses


def course(cid, sis):
    """A Canvas course whose SIS ID is *sis*."""
    return Course(course_id=cid, name=sis, course_code=sis, sis_course_id=sis, enrollment_term_id=121)


# --- planning ---------------------------------------------------------------

async def test_report_plan_audits_only_report_courses_and_flags_unresolved():
    """Report-scoped planning audits only the report's courses and lists the ones not found in Canvas."""
    repo = FakeRepo([
        course(1, "202610-THE-115-OL-C"),
        course(2, "202610-PHL-212-OL-A"),   # in the term, NOT in the report
        course(3, "202610-BIO-101-A"),
    ])
    records = [
        rec("S1", "THE-115-OL-C"),
        rec("S2", "BIO-101-A"),
        rec("S3", "ENG-999-A"),              # not in Canvas for this term
        rec("S4", None),                     # unparseable course text
    ]
    plan = await build_report_plan(
        repo, term_ids=[121], records=records, engines=["new", "classic"], types=None,
    )
    assert sorted({s.course_id for s in plan.steps}) == [1, 3]
    assert len(plan.steps) == 4                      # 2 courses x 2 engines
    assert all(s.kind == StepKind.COURSE and s.course is not None for s in plan.steps)
    assert plan.unresolved_course_keys == ["ENG-999-A"]
    assert plan.total_records == 4
    assert {r.student_id for r in plan.records} == {"S1", "S2", "S4"}  # S3 left out, S4 kept
    assert repo.calls == [(121, "new")]              # one course-list call per term


# --- scoping ------------------------------------------------------------------

RECORDS = [
    rec("S1", "THE-115-OL-C"),
    rec("S1", "BIO-101-A"),
    rec("S2", "THE-115-OL-C"),
    rec("S3", None),
]


def test_scope_course_keeps_only_audited_courses():
    """Course mode compares only report rows for audited courses."""
    kept = scope_records(RECORDS, mode=MODE_COURSE, course_keys={"THE-115-OL-C"}, student_ids=set())
    assert {(r.student_id, r.course_key) for r in kept} == {("S1", "THE-115-OL-C"), ("S2", "THE-115-OL-C")}


def test_scope_term_drops_unparseable_course_rows():
    """Term mode leaves out report rows whose course couldn't be parsed."""
    kept = scope_records(RECORDS, mode=MODE_TERM, course_keys={"THE-115-OL-C", "BIO-101-A"}, student_ids=set())
    assert all(r.course_key for r in kept) and len(kept) == 3


def test_scope_user_keeps_that_students_rows_in_any_course():
    """User mode compares that student's rows in every course."""
    kept = scope_records(RECORDS, mode=MODE_USER, course_keys=set(), student_ids={"S1"})
    assert {(r.student_id, r.course_key) for r in kept} == {("S1", "THE-115-OL-C"), ("S1", "BIO-101-A")}


def test_scope_user_plus_course_requires_both():
    """User + course mode needs both the student and the course to match."""
    kept = scope_records(
        RECORDS, mode=MODE_USER, course_keys={"BIO-101-A"}, student_ids={"S1", "S2"}, course_given=True,
    )
    assert [(r.student_id, r.course_key) for r in kept] == [("S1", "BIO-101-A")]


def test_scope_report_mode_passes_everything_through():
    """Report mode keeps every record (already narrowed at planning time)."""
    assert scope_records(RECORDS, mode=MODE_REPORT, course_keys=set(), student_ids=set()) == RECORDS


# --- full comparison -------------------------------------------------------

def test_report_mode_comparison_covers_ok_extra_and_unmatched():
    """A report-mode comparison yields ok, extra and unmatched-student findings."""
    records = [
        rec("S1", "THE-115-OL-C"),    # Canvas has it   -> ok
        rec("S2", "THE-115-OL-C"),    # Canvas lacks it -> missing
        rec("S9", "THE-115-OL-C"),    # not in Canvas roster -> unmatched_student
    ]
    rows = [
        row("S1", 11, "202610-THE-115-OL-C", has=True),
        row("S2", 12, "202610-THE-115-OL-C", has=False),
        row("S5", 15, "202610-THE-115-OL-C", has=True),   # not in the report -> extra
    ]
    out = build_comparison(
        records=records, rows=rows, mode=MODE_REPORT,
        total_report_rows=5, unresolved_course_keys=["ENG-999-A", "ENG-999-A"],
    )
    s = out["summary"]
    assert (s["ok"], s["missing"], s["extra"], s["unmatched_student"]) == (1, 1, 1, 1)
    extra = [f for f in out["findings"] if f["kind"] == "extra"]
    assert extra[0]["student_id"] == "S5"
    assert out["scope"] == {
        "mode": "report", "report_rows_total": 5, "report_rows_compared": 3,
        "report_rows_out_of_scope": 2, "unresolved_course_keys": ["ENG-999-A"],
    }


def test_quiz_search_does_not_drown_in_unrelated_report_rows():
    """A one-quiz audit compares only its own course, not the whole report."""
    records = [rec("S1", "THE-115-OL-C")] + [rec(f"X{i}", "BIO-101-A") for i in range(50)]
    rows = [row("S1", 11, "202610-THE-115-OL-C", has=True)]
    out = build_comparison(records=records, rows=rows, mode=MODE_COURSE, course_given=True)
    assert out["summary"]["ok"] == 1
    assert len(out["findings"]) == 1
    assert out["scope"]["report_rows_out_of_scope"] == 50
