"""Ported from the reference's tests/core/test_output_split.py, unchanged (module import path only)."""
import pandas as pd
import pytest

from tools.lpi_management.core.output_split import format_dates_for_csv, split_request_list_by_location
from tools.lpi_management.core.request_assembly import REQUEST_LIST_COLUMNS


def _row(course_id, section, open_date, close_date, reports_date):
    """Build one Request List row with the given CourseID, Section, and dates."""
    return {
        "CourseID": course_id, "CourseAbbrev": "BIO", "CourseNumber": "122",
        "Section": section, "CourseType": 2, "InstructorID": "12345",
        "LastName": "Sample", "FirstName": "Dana", "Form": "L15",
        "OpenDate": open_date, "CloseDate": close_date, "ReportsAvailable": reports_date,
    }


@pytest.fixture
def fake_request_list():
    """One Online, one Gaming, and two On-Ground rows (one with no dates)."""
    return pd.DataFrame(
        [
            _row("202610-BIO-122-OL-A", "OL A", pd.Timestamp("2026-11-27"), pd.Timestamp("2026-12-09"), pd.Timestamp("2026-12-21")),
            _row("202610GA-PHL-113-GA-1", "GA 1", pd.Timestamp("2026-11-20"), pd.Timestamp("2026-12-06"), pd.Timestamp("2026-12-25")),
            _row("202610-PSY-307-A", "A", pd.Timestamp("2026-11-15"), pd.Timestamp("2026-12-04"), pd.Timestamp("2026-12-21")),
            _row("202610-PSY-308-B", "B", pd.NaT, pd.NaT, pd.NaT),
        ],
        columns=REQUEST_LIST_COLUMNS,
    )


def test_dates_are_formatted_mm_dd_yy(fake_request_list):
    """Dates are rewritten as MM/DD/YY strings for IASystems."""
    result = format_dates_for_csv(fake_request_list)
    bio = result[result["CourseID"] == "202610-BIO-122-OL-A"].iloc[0]

    assert bio["CloseDate"] == "12/09/26"
    assert bio["OpenDate"] == "11/27/26"
    assert bio["ReportsAvailable"] == "12/21/26"


def test_missing_dates_become_blank_not_nat_string(fake_request_list):
    """Missing dates become empty strings, never the text "NaT"."""
    result = format_dates_for_csv(fake_request_list)
    psy308 = result[result["CourseID"] == "202610-PSY-308-B"].iloc[0]

    assert psy308["OpenDate"] == ""
    assert psy308["CloseDate"] == ""
    assert psy308["ReportsAvailable"] == ""


def test_split_buckets_by_section_token(fake_request_list):
    """Rows land in the Gaming, Online, or On-Ground file according to their Section."""
    split = split_request_list_by_location(fake_request_list)

    assert list(split["Online"]["CourseID"]) == ["202610-BIO-122-OL-A"]
    assert list(split["Gaming"]["CourseID"]) == ["202610GA-PHL-113-GA-1"]
    assert set(split["On-Ground"]["CourseID"]) == {"202610-PSY-307-A", "202610-PSY-308-B"}


def test_split_rows_add_up_to_the_input(fake_request_list):
    """No row is lost or duplicated by the split."""
    split = split_request_list_by_location(fake_request_list)
    total = sum(len(df) for df in split.values())

    assert total == len(fake_request_list)


def test_each_split_keeps_the_full_column_layout(fake_request_list):
    """Every split file has the full Request List column layout."""
    split = split_request_list_by_location(fake_request_list)

    for df in split.values():
        assert list(df.columns) == REQUEST_LIST_COLUMNS


def test_split_dates_are_already_csv_formatted(fake_request_list):
    """The split output already carries MM/DD/YY date strings."""
    split = split_request_list_by_location(fake_request_list)
    bio = split["Online"].iloc[0]

    assert bio["CloseDate"] == "12/09/26"
