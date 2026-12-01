"""
Sample upload files for demo mode, generated from the demo ``World``.

Some tools compare Canvas against a file someone uploads. In demo mode
these files are built from the same fake university, so the comparison
finds real (fake) matches and gaps:

- ``cas_report.xlsx``: the approved-accommodations report Accommodations
  Audit checks Canvas against, in the column layout it validates.
- ``gk_parents.csv``: the Slate export GK Student Activity reads parent
  emails from.
- ``lpi_section_master.xlsx``, ``lpi_nat_sci_core.xlsx`` and
  ``evaluation_list_Fa25.csv``: LPI Management's three stored files, for
  the Fall 2026 sections.
"""

from __future__ import annotations

import csv
import io
from typing import Callable

import openpyxl

from elearning_shared.demo.world import World

_CAS_HEADER = [
    "Request #", "Last Name", "First Name", "Email", "Student ID",
    "Approved", "Semester", "Nonacademic", "Course", "Instructor",
    "Start Date", "End Date", "Semester", "Campus",
    "Requested Accommodation", "Approved",
]
_TERM_LABEL = {117: "Spring 2026", 121: "Fall 2026"}


def _course_text(course: dict) -> str:
    """'General Psychology (PSY 105 OL A)': the free-text course column CAS exports."""
    sis = course.get("sis_course_id") or ""
    tail = sis.split("-", 1)[1] if "-" in sis else course.get("course_code", "")
    return f"{course['name'].split(' (')[0]} ({' '.join(tail.split('-'))})"


def cas_report_xlsx(world: World) -> bytes:
    """Every accommodated student's approved testing accommodations, per course."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Requests"
    ws.append(_CAS_HEADER)
    request_no = 7000
    for uid, acc in sorted(world.accommodated.items()):
        user = world.users[uid]
        for e in world.enrollments:
            course = world.courses.get(e["course_id"])
            if (e["user_id"] != uid or e["type"] != "StudentEnrollment" or not course
                    or course["enrollment_term_id"] not in _TERM_LABEL):
                continue
            semester = _TERM_LABEL[course["enrollment_term_id"]]
            teacher = next(iter(world.teachers_of(course["id"])), {"name": ""})
            labels = [f"Testing Accommodations/Extended Test Time {acc['extra_time']:g}x"]
            if acc.get("split_test"):
                labels.append("Tests Divided for Separate Days")
            if acc.get("spell_check"):
                labels.append("Spell Checker Use")
            labels.append("Classroom/Preferential Seating")      # not a Canvas setting: ignored
            for label in labels:
                request_no += 1
                ws.append([request_no, user["last_name"], user["first_name"], user["email"], user["sis_user_id"],
                           "Approved", semester, "No", _course_text(course), teacher["name"],
                           course.get("start_at", "")[:10], course.get("end_at", "")[:10], semester,
                           "Main Campus", label, "2026-08-15 10:00"])
    # A couple of rows the parser must skip: a denied request and a housing one.
    some = world.students[0]
    ws.append([request_no + 1, some["last_name"], some["first_name"], some["email"], some["sis_user_id"],
               "Denied", "Fall 2026", "No", "", "", "", "", "Fall 2026", "Main Campus",
               "Testing Accommodations/Extended Test Time 2x", ""])
    ws.append([request_no + 2, some["last_name"], some["first_name"], some["email"], some["sis_user_id"],
               "Approved", "Fall 2026", "Yes", "", "", "", "", "Fall 2026", "Main Campus",
               "Housing/Single Room", "2026-08-15 10:00"])
    summary = wb.create_sheet("Summary")
    summary.append(["Accommodation"])
    for label in ("Extended Test Time 1.5x", "Extended Test Time 2x", "Tests Divided for Separate Days",
                  "Spell Checker Use", "Preferential Seating", "Single Room"):
        summary.append([label])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def gk_parents_csv(world: World) -> bytes:
    """A Slate-style export: GK students with their parents' emails (some missing)."""
    gk_ids = {c["id"] for c in world.courses.values() if c.get("_kind") == "gk"}
    students = {e["user_id"] for e in world.enrollments if e["course_id"] in gk_ids and e["type"] == "StudentEnrollment"}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["First", "Last", "Email", "FUS Email", "Partnership Start Term and Year",
                "Mom Email", "Dad Email", "Legal Guardian Email"])
    for i, uid in enumerate(sorted(students)):
        u = world.users[uid]
        last = u["last_name"].lower()
        mom = f"{last}.family{i}@example.com" if i % 5 != 4 else ""
        dad = f"{last}{i}.dad@example.net" if i % 3 == 0 else ""
        guardian = f"guardian{i}@example.org" if i % 11 == 7 else ""
        w.writerow([u["first_name"], u["last_name"], f"{u['first_name'].lower()}{i}@example.com", u["email"],
                    "Fall 2026", mom, dad, guardian])
    return buf.getvalue().encode("utf-8")


def _fall_sections(world: World) -> list[tuple[dict, dict]]:
    """(course, teacher) for every Fall 2026 section that has a teacher."""
    out = []
    for c in sorted(world.courses.values(), key=lambda c: c["id"]):
        teachers = world.teachers_of(c["id"])
        if c["enrollment_term_id"] == 121 and c.get("sis_course_id") and teachers:
            out.append((c, teachers[0]))
    return out


def _xlsx(rows: list[list], header: list[str], sheet: str = "Sheet1") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def lpi_section_master_xlsx(world: World) -> bytes:
    """The registrar's Section Master export for Fall 2026 (one row per section)."""
    rows = []
    for c, teacher in _fall_sections(world):
        _, dept, num, section = c["sis_course_id"].split("-", 3)
        rows.append([2026, 10, None, c["sis_course_id"], dept, int(num), section.replace("-", " "),
                     int(teacher["sis_user_id"]), "2026-08-24", "2026-12-11"])
    return _xlsx(rows, ["YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
                        "Section", "LEAD_INSTRUCTR_ID", "FIRST_BEGIN_DTE", "LAST_END_DTE"])


def lpi_nat_sci_core_xlsx(world: World) -> bytes:
    """The Online Natural Science Core course list."""
    return _xlsx([["BIO", "101"], ["CHM", "110"]], ["crs_comp1", "crs_comp2"])


def lpi_history_csv(world: World) -> bytes:
    """Last fall's evaluation list: which Form each instructor's section used."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Term", "Year", "InstructorID", "CourseAbbrev", "CourseNumber", "Section", "Form"])
    for i, (c, teacher) in enumerate(_fall_sections(world)):
        if i % 3:
            continue
        _, dept, num, section = c["sis_course_id"].split("-", 3)
        online = section.startswith("OL")
        w.writerow(["Fall Online" if online else "Fall On-Ground", 2025, teacher["sis_user_id"], dept, num,
                    section.replace("-", " "), "L15" if online else "A14"])
    return buf.getvalue().encode("utf-8")


# name -> (description, media type, builder)
SAMPLES: dict[str, tuple[str, str, Callable[[World], bytes]]] = {
    "cas_report.xlsx": (
        "Approved-accommodations report for Accommodations Audit (upload it on that tool's page)",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", cas_report_xlsx),
    "gk_parents.csv": (
        "Parent-email export for GK Student Activity (upload it on that tool's Parent emails card)",
        "text/csv", gk_parents_csv),
    "lpi_section_master.xlsx": (
        "Section Master export for LPI Management (Stored files: Section Master)",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", lpi_section_master_xlsx),
    "lpi_nat_sci_core.xlsx": (
        "Online Natural Science Core list for LPI Management (Stored files: Nat Sci Core list)",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", lpi_nat_sci_core_xlsx),
    "evaluation_list_Fa25.csv": (
        "A past term's evaluation list for LPI Management (Stored files: Historical evaluation CSVs)",
        "text/csv", lpi_history_csv),
}
