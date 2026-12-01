"""
Parser for the Center for Academic Success (CAS) approved-accommodations report.

CAS exports an xlsx of every request they've processed, across every
accommodation type they track — housing, dining, classroom, testing, and
more. This module reads that export and narrows it to the slice this
tool can actually verify in Canvas: extra time, split tests (a test
divided into parts), and spell check.

This is the "gold standard" — the source of truth this tool checks
Canvas against, not the other way around. A student showing up here as
approved for extended time and *not* showing up in Canvas with extra
time configured is the actual audit finding; everything upstream in
this module exists to get two messy, differently-shaped datasets onto
the same join key.

Report shape
------------
The export has (at least) two sheets: one with a row per
(student, course, requested accommodation), and a "Summary" sheet
listing every distinct accommodation label the office has ever
recorded (used here only to help a human — not this module — audit
the ``CANVAS_RELEVANT_LABELS`` map below for completeness).

We locate the data sheet by its header row rather than its name (sheet
titles get truncated or renamed run to run) and validate the header
against the expected column layout before trusting the positions
below. The header carries two duplicate column names — "Semester"
(request semester vs. current semester) and "Approved" (status text vs.
approval timestamp) — so columns are addressed by position, not name.

    0  Request #                 6  Semester (requested)
    1  Last Name                 7  Nonacademic
    2  First Name                8  Course
    3  Email                     9  Instructor
    4  Student ID               10  Start Date
    5  Approved (status)        11  End Date
                                 12  Semester (duplicate — unused)
                                 13  Campus
                                 14  Requested Accommodation
                                 15  Approved (timestamp)

Course-key matching
--------------------
The "Course" column is free text like
``"Foundations of Ethics (PHL 212 OL  C)"``. The parenthesised part,
once whitespace-collapsed and hyphen-joined, is byte-for-byte the same
format as the tail of a Canvas ``sis_course_id`` (e.g. a course with
SIS ID ``202120-BUS-601-OL-1A`` has course key ``BUS-601-OL-1A``, and
a gold-standard row reading ``"(BUS 601 OL 1A)"`` normalizes to the
same string). ``course_key`` is computed here; the Canvas-side half of
this match lives in ``reconciliation.py``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import openpyxl

from elearning_shared.exceptions import ElearningError
from tools.accommodations_audit.repos.base import AccommodationType

logger = logging.getLogger(__name__)


class GoldStandardFormatError(ElearningError):
    """The uploaded report doesn't match the expected column layout."""


# Expected header, by position. Used to validate the sheet before trusting
# column indices — if CAS changes its export format,
# this raises a clear error instead of silently misreading columns.
_EXPECTED_HEADER = [
    "Request #", "Last Name", "First Name", "Email", "Student ID",
    "Approved", "Semester", "Nonacademic", "Course", "Instructor",
    "Start Date", "End Date", "Semester", "Campus",
    "Requested Accommodation", "Approved",
]

_COURSE_PAREN_RE = re.compile(r"\(([^)]+)\)\s*$")


# ---------------------------------------------------------------------------
# Label → AccommodationType mapping
#
# The CAS accommodation taxonomy has ~150 distinct labels covering
# housing, dining, classroom, and testing accommodations. Only labels that
# correspond to a Canvas quiz-level setting this tool audits belong here —
# everything else (housing, notetaking, classroom seating, etc.) has no
# Canvas equivalent and is correctly excluded from reconciliation, not a
# gap in this map.
#
# CAS never approves extra attempts or date extensions, so neither appears
# here. Those are reported on their own by the stand-alone "Extensions &
# attempts" report (extensions.py), with no standard to compare against.
#
# This map is the piece most likely to need a human's institutional
# knowledge to get right — review it against the Summary sheet's label
# list periodically, especially after CAS changes its form.
# ---------------------------------------------------------------------------

CANVAS_RELEVANT_LABELS: dict[str, AccommodationType] = {
    "Extended Test Time 1.5x": AccommodationType.EXTRA_TIME,
    "Extended Test Time 2x": AccommodationType.EXTRA_TIME,
    "Extended Test Time 3x": AccommodationType.EXTRA_TIME,
    "Tests Divided for Separate Days": AccommodationType.SPLIT_TEST,
    "Respondus Word Processor with Spell Check": AccommodationType.SPELL_CHECK,
    "Spell Checker Use": AccommodationType.SPELL_CHECK,
    "Word Processor – Written Response Test Questions": AccommodationType.SPELL_CHECK,
}

# Case-insensitive lookup index, built once at import time.
_CANVAS_RELEVANT_LABELS_CI: dict[str, AccommodationType] = {
    label.strip().lower(): atype for label, atype in CANVAS_RELEVANT_LABELS.items()
}


def map_accommodation_label(raw_label: str | None) -> AccommodationType | None:
    """
    Map a free-text accommodation label to an ``AccommodationType``.

    Returns ``None`` for labels with no Canvas equivalent (the large
    majority — housing, dining, classroom, etc.) or for empty input.

    Matching is case-insensitive but otherwise exact — first against the
    whole string, then against each ``/``-separated segment. The segment
    fallback exists because live exports have been observed to compound a
    category prefix onto the specific label (e.g. ``"Testing
    Accommodations/Extended Test Time 1.5x"``, where the Summary sheet's
    canonical label list shows only ``"Extended Test Time 1.5x"``). No
    fuzzy or substring matching beyond that — silently mapping the wrong
    label to a Canvas setting produces a false compliance finding.
    """
    if not raw_label:
        return None
    stripped = raw_label.strip().lower()
    hit = _CANVAS_RELEVANT_LABELS_CI.get(stripped)
    if hit is not None:
        return hit
    for segment in raw_label.split("/"):
        hit = _CANVAS_RELEVANT_LABELS_CI.get(segment.strip().lower())
        if hit is not None:
            return hit
    return None


def extract_course_key(course_text: str | None) -> str | None:
    """
    Pull the normalized course key out of a free-text course field.

    ``"Foundations of Ethics (PHL 212 OL  C)"`` → ``"PHL-212-OL-C"``.
    Whitespace runs (including the double space Excel exports produce)
    collapse to single hyphens. Returns ``None`` if no parenthesized
    group is found at the end of the string.
    """
    if not course_text:
        return None
    match = _COURSE_PAREN_RE.search(course_text)
    if not match:
        return None
    tokens = match.group(1).split()
    if not tokens:
        return None
    return "-".join(tokens).upper()


@dataclass
class ApprovedAccommodation:
    """One approved-and-Canvas-relevant row from the gold standard report."""

    request_id: str | None
    student_id: str            # normalized SIS/Banner ID, as a string
    last_name: str | None
    first_name: str | None
    email: str | None
    semester_requested: str | None
    nonacademic: bool
    course_raw: str | None
    course_key: str | None     # normalized, e.g. "PHL-212-OL-C"; None if unparseable
    instructor: str | None
    campus: str | None
    accommodation_raw: str
    accommodation_type: AccommodationType  # never None — filtered before construction
    approved_at: datetime | None

    @property
    def student_name(self) -> str:
        """'First Last' for display in findings, or the student ID if both names are blank."""
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or self.student_id


@dataclass
class GoldStandardLoadResult:
    """Everything parsed from one gold-standard upload, plus load-time stats."""

    records: list[ApprovedAccommodation]
    total_rows: int              # every non-blank data row, any status
    approved_rows: int           # status == "Approved"
    canvas_relevant_rows: int    # approved AND accommodation_type mapped
    unparseable_course_rows: int  # approved + relevant, but course_key is None


def _find_data_sheet(wb: openpyxl.Workbook):
    """Locate the sheet whose header row matches the expected data layout."""
    for ws in wb.worksheets:
        first_cell = ws.cell(row=1, column=1).value
        if first_cell and str(first_cell).strip() == "Request #":
            return ws
    raise GoldStandardFormatError(
        "Could not find a sheet with a 'Request #' header — this doesn't "
        "look like the accommodations report export."
    )


def _validate_header(ws) -> None:
    """Confirm the header row matches the expected layout before trusting positions."""
    header = [ws.cell(row=1, column=i + 1).value for i in range(len(_EXPECTED_HEADER))]
    header = [str(h).strip() if h is not None else None for h in header]
    if header != _EXPECTED_HEADER:
        raise GoldStandardFormatError(
            f"Unexpected header row. Expected {_EXPECTED_HEADER!r}, got {header!r}. "
            f"The report format may have changed — update the column-position "
            f"mapping in gold_standard.py before re-running."
        )


def load_gold_standard(path: str | Path) -> GoldStandardLoadResult:
    """
    Parse the official accommodations report into Canvas-relevant records.

    Only rows with status "Approved" are kept, and only those whose
    accommodation label maps to a Canvas-auditable type via
    ``CANVAS_RELEVANT_LABELS``. Everything else is still counted in the
    returned stats so nothing silently disappears from the picture.

    Raises
    ------
    GoldStandardFormatError
        If no data sheet is found, or its header doesn't match the
        expected layout.
    """
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = _find_data_sheet(wb)
    _validate_header(ws)

    records: list[ApprovedAccommodation] = []
    total_rows = 0
    approved_rows = 0
    canvas_relevant_rows = 0
    unparseable_course_rows = 0

    for row in ws.iter_rows(min_row=2, values_only=True):
        if row is None or all(c is None for c in row):
            continue
        total_rows += 1

        (request_id, last_name, first_name, email, student_id,
         status, semester_requested, nonacademic, course_raw, instructor,
         _start_date, _end_date, _semester_dup, campus,
         accommodation_raw, approved_at) = row[:16]

        if not status or str(status).strip().lower() != "approved":
            continue
        approved_rows += 1

        accommodation_type = map_accommodation_label(
            str(accommodation_raw) if accommodation_raw else None
        )
        if accommodation_type is None:
            continue
        canvas_relevant_rows += 1

        course_key = extract_course_key(str(course_raw) if course_raw else None)
        if course_key is None:
            unparseable_course_rows += 1
            logger.warning(
                "Gold standard row %s: could not parse a course key from %r",
                request_id, course_raw,
            )

        records.append(ApprovedAccommodation(
            request_id=str(request_id) if request_id is not None else None,
            student_id=str(student_id).strip() if student_id is not None else "",
            last_name=last_name,
            first_name=first_name,
            email=email,
            semester_requested=semester_requested,
            nonacademic=str(nonacademic).strip().lower() == "yes",
            course_raw=course_raw,
            course_key=course_key,
            instructor=instructor,
            campus=campus,
            accommodation_raw=str(accommodation_raw),
            accommodation_type=accommodation_type,
            approved_at=approved_at if isinstance(approved_at, datetime) else None,
        ))

    logger.info(
        "Gold standard loaded: %d total rows, %d approved, %d Canvas-relevant "
        "(%d with unparseable course text)",
        total_rows, approved_rows, canvas_relevant_rows, unparseable_course_rows,
    )

    return GoldStandardLoadResult(
        records=records,
        total_rows=total_rows,
        approved_rows=approved_rows,
        canvas_relevant_rows=canvas_relevant_rows,
        unparseable_course_rows=unparseable_course_rows,
    )
