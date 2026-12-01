"""Unit tests for the gold-standard accommodations report parser."""

from __future__ import annotations

import openpyxl
import pytest

from tools.accommodations_audit.gold_standard import (
    CANVAS_RELEVANT_LABELS,
    GoldStandardFormatError,
    extract_course_key,
    load_gold_standard,
    map_accommodation_label,
)
from tools.accommodations_audit.repos.base import AccommodationType

_HEADER = [
    "Request #", "Last Name", "First Name", "Email", "Student ID",
    "Approved", "Semester", "Nonacademic", "Course", "Instructor",
    "Start Date", "End Date", "Semester", "Campus",
    "Requested Accommodation", "Approved",
]


def _make_workbook(path, rows, *, sheet_name="Online Courses + Semester Reque", header=None):
    """Build a minimal xlsx fixture matching the gold-standard export shape."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(header if header is not None else _HEADER)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def _row(
    request_id="R1", last="Smith", first="Jo", email="jo@x.edu", sid="12345",
    status="Approved", sem_req="Fall 26", nonacademic="No",
    course="Foo (PHL 212 OL  C)", instr="I. Structor",
    start=None, end=None, sem_dup="Fall 26", campus="OL",
    accommodation="Extended Test Time 1.5x", approved_at=None,
):
    """One report row in the 16-column export layout; every column can be overridden."""
    return [request_id, last, first, email, sid, status, sem_req, nonacademic,
            course, instr, start, end, sem_dup, campus, accommodation, approved_at]


# ---------------------------------------------------------------------------
# extract_course_key
# ---------------------------------------------------------------------------

class TestExtractCourseKey:
    """extract_course_key: pulling 'PHL-212-OL-C' out of free-text course names."""
    def test_normal_case(self):
        """The parenthesised part becomes a hyphen-joined key."""
        assert extract_course_key("Foundations of Ethics (PHL 212 OL  C)") == "PHL-212-OL-C"

    def test_no_modality_token(self):
        """A course without a modality token still parses."""
        assert extract_course_key("Intro to Theology (THE 110 A)") == "THE-110-A"

    def test_double_space_collapses(self):
        """Excel's double spaces collapse to a single hyphen."""
        assert extract_course_key("X (BUS  601   OL  1A)") == "BUS-601-OL-1A"

    def test_no_parens_returns_none(self):
        """Text with no parentheses has no key."""
        assert extract_course_key("No parens here") is None

    def test_empty_string_returns_none(self):
        """An empty string has no key."""
        assert extract_course_key("") is None

    def test_none_returns_none(self):
        """None has no key."""
        assert extract_course_key(None) is None

    def test_result_is_uppercase(self):
        """The key is upper-cased to match Canvas SIS IDs."""
        assert extract_course_key("x (phl 212 ol c)") == "PHL-212-OL-C"


# ---------------------------------------------------------------------------
# map_accommodation_label
# ---------------------------------------------------------------------------

class TestMapAccommodationLabel:
    """map_accommodation_label: which report labels correspond to Canvas settings."""
    def test_known_label_maps(self):
        """A known extended-time label maps to EXTRA_TIME."""
        assert map_accommodation_label("Extended Test Time 1.5x") == AccommodationType.EXTRA_TIME

    def test_case_insensitive(self):
        """Label matching ignores case."""
        assert map_accommodation_label("extended test time 1.5x") == AccommodationType.EXTRA_TIME

    def test_whitespace_tolerant(self):
        """Surrounding whitespace is ignored."""
        assert map_accommodation_label("  Extended Test Time 1.5x  ") == AccommodationType.EXTRA_TIME

    def test_spell_check_label(self):
        """A spell-check label maps to SPELL_CHECK."""
        assert map_accommodation_label("Spell Checker Use") == AccommodationType.SPELL_CHECK

    def test_unrelated_label_returns_none(self):
        """A label with no Canvas equivalent maps to None."""
        assert map_accommodation_label("Emotional Support Animal") is None

    def test_none_input_returns_none(self):
        """None maps to None."""
        assert map_accommodation_label(None) is None

    def test_empty_string_returns_none(self):
        """An empty label maps to None."""
        assert map_accommodation_label("") is None

    def test_no_extra_attempt_or_extension_mapping_exists(self):
        """CAS never approves extra attempts or date extensions; those have their own report."""
        assert AccommodationType.EXTRA_ATTEMPT not in CANVAS_RELEVANT_LABELS.values()
        assert AccommodationType.DATE_EXTENSION not in CANVAS_RELEVANT_LABELS.values()

    def test_split_test_label_maps(self):
        """'Tests Divided for Separate Days' (with the live export's category prefix) is a split test."""
        assert map_accommodation_label(
            "Testing Accommodations/Tests Divided for Separate Days"
        ) == AccommodationType.SPLIT_TEST

    def test_breaks_during_tests_is_not_a_split_test(self):
        """Breaks happen inside one sitting: no Canvas setting, not mapped."""
        assert map_accommodation_label("Testing Accommodations/Breaks During Tests") is None

    def test_compound_label_with_category_prefix(self):
        """Live exports observed compounding a category prefix with '/'."""
        result = map_accommodation_label("Testing Accommodations/Extended Test Time 1.5x")
        assert result == AccommodationType.EXTRA_TIME

    def test_compound_label_case_insensitive_segment(self):
        """A 'Category/Label' compound matches its label segment regardless of case."""
        result = map_accommodation_label("testing accommodations/spell checker use")
        assert result == AccommodationType.SPELL_CHECK

    def test_compound_label_no_matching_segment_returns_none(self):
        """A compound label with no known segment maps to None."""
        result = map_accommodation_label("Housing/Emotional Support Animal")
        assert result is None

    def test_whole_string_match_takes_priority_over_segment_split(self):
        # Not a compound label at all — should still match directly.
        """An exact whole-label match wins before splitting on '/'."""
        assert map_accommodation_label("Extended Test Time 1.5x") == AccommodationType.EXTRA_TIME


# ---------------------------------------------------------------------------
# load_gold_standard — sheet detection & header validation
# ---------------------------------------------------------------------------

class TestSheetDetection:
    """Finding the data sheet by its header, whatever it's named."""
    def test_finds_sheet_by_request_hash_header_regardless_of_title(self, tmp_path):
        """The sheet whose A1 is 'Request #' is used whatever its title."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row()], sheet_name="Q3 Export (final) v2")
        result = load_gold_standard(path)
        assert result.total_rows == 1

    def test_ignores_a_summary_sheet_that_comes_first(self, tmp_path):
        """A leading Summary sheet is skipped in favour of the data sheet."""
        path = tmp_path / "report.xlsx"
        wb = openpyxl.Workbook()
        summary = wb.active
        summary.title = "Summary 1"
        summary.append(["Requested Accommodation", None])
        summary.append(["Some Label", 0])

        data = wb.create_sheet("Data")
        data.append(_HEADER)
        data.append(_row())
        wb.save(path)

        result = load_gold_standard(path)
        assert result.total_rows == 1

    def test_no_matching_sheet_raises(self, tmp_path):
        """A workbook with no data sheet raises GoldStandardFormatError."""
        path = tmp_path / "report.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Not", "The", "Right", "Header"])
        wb.save(path)

        with pytest.raises(GoldStandardFormatError, match="Request #"):
            load_gold_standard(path)


class TestHeaderValidation:
    """Checking the header layout before trusting column positions."""
    def test_wrong_header_raises(self, tmp_path):
        """A header that differs from the expected layout raises."""
        path = tmp_path / "report.xlsx"
        bad_header = list(_HEADER)
        bad_header[5] = "Status"  # renamed from "Approved"
        _make_workbook(path, [_row()], header=bad_header)

        with pytest.raises(GoldStandardFormatError, match="Unexpected header"):
            load_gold_standard(path)

    def test_correct_header_passes(self, tmp_path):
        """The expected header loads without error."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row()])
        result = load_gold_standard(path)
        assert result.total_rows == 1


# ---------------------------------------------------------------------------
# load_gold_standard — row filtering and stats
# ---------------------------------------------------------------------------

class TestRowFiltering:
    """Which rows become ApprovedAccommodation records, and how they're counted."""
    def test_approved_and_relevant_row_is_kept(self, tmp_path):
        """An approved row with a Canvas-relevant label becomes a record."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(accommodation="Extended Test Time 1.5x")])
        result = load_gold_standard(path)

        assert len(result.records) == 1
        assert result.records[0].accommodation_type == AccommodationType.EXTRA_TIME
        assert result.total_rows == 1
        assert result.approved_rows == 1
        assert result.canvas_relevant_rows == 1

    def test_non_approved_status_excluded(self, tmp_path):
        """A denied row is counted but not kept."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(status="Denied", accommodation="Extended Test Time 1.5x")])
        result = load_gold_standard(path)

        assert result.records == []
        assert result.total_rows == 1
        assert result.approved_rows == 0
        assert result.canvas_relevant_rows == 0

    def test_pending_status_excluded(self, tmp_path):
        """A pending row is not kept."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(status="Pending", accommodation="Extended Test Time 1.5x")])
        result = load_gold_standard(path)
        assert result.records == []

    def test_non_canvas_relevant_label_excluded_but_counted(self, tmp_path):
        """An approved housing-type row counts as approved but isn't Canvas-relevant."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(accommodation="Emotional Support Animal")])
        result = load_gold_standard(path)

        assert result.records == []
        assert result.approved_rows == 1
        assert result.canvas_relevant_rows == 0

    def test_blank_row_skipped_entirely(self, tmp_path):
        """A completely blank row isn't counted at all."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(), [None] * 16])
        result = load_gold_standard(path)
        assert result.total_rows == 1

    def test_unparseable_course_counted_and_still_included(self, tmp_path):
        """A row whose course can't be parsed is kept with course_key None and counted."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(course="No parens here")])
        result = load_gold_standard(path)

        assert len(result.records) == 1
        assert result.records[0].course_key is None
        assert result.unparseable_course_rows == 1

    def test_student_id_normalized_to_string(self, tmp_path):
        """A numeric student ID is stored as a string."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(sid=12345)])  # int, not str
        result = load_gold_standard(path)
        assert result.records[0].student_id == "12345"

    def test_multiple_rows_mixed_outcomes(self, tmp_path):
        """A mix of rows produces the right records and counts."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [
            _row(request_id="R1", accommodation="Extended Test Time 1.5x"),
            _row(request_id="R2", status="Denied", accommodation="Extended Test Time 2x"),
            _row(request_id="R3", accommodation="Dog"),
            _row(request_id="R4", accommodation="Spell Checker Use"),
        ])
        result = load_gold_standard(path)

        assert result.total_rows == 4
        assert result.approved_rows == 3       # R1, R3, R4 (R2 denied)
        assert result.canvas_relevant_rows == 2  # R1, R4 (R3 is "Dog" — housing)
        ids = {r.request_id for r in result.records}
        assert ids == {"R1", "R4"}

    def test_student_name_property(self, tmp_path):
        """student_name joins first and last names."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(first="Jo", last="Smith")])
        result = load_gold_standard(path)
        assert result.records[0].student_name == "Jo Smith"

    def test_nonacademic_flag_parsed(self, tmp_path):
        """'Yes' in the Nonacademic column becomes True."""
        path = tmp_path / "report.xlsx"
        _make_workbook(path, [_row(nonacademic="Yes")])
        result = load_gold_standard(path)
        assert result.records[0].nonacademic is True
