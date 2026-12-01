"""Ported from the reference's tests/core/test_request_assembly.py, unchanged (module import path only)."""
import pandas as pd
import pytest

from tools.lpi_management.core.request_assembly import REQUEST_LIST_COLUMNS, assemble_request_list


@pytest.fixture
def fake_request_rows():
    """One online row with a known instructor and dates, one on-ground row with an unknown instructor and no dates."""
    return pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-122-OL-A", "CRS_ABBREV": "BIO", "CRS_NUMBER": "122",
                "SECTION": "OL A", "MODALITY": "Online", "LEAD_INSTRUCTR_ID": 300001.0,
                "FORM": "L15", "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"),
                "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            },
            {
                "SIS_ID": "202610-PSY-307-A", "CRS_ABBREV": "PSY", "CRS_NUMBER": "307",
                "SECTION": "A", "MODALITY": "On-Ground", "LEAD_INSTRUCTR_ID": 999999.0,
                "FORM": "X", "FIRST_BEGIN_DTE": pd.NaT, "LAST_END_DTE": pd.NaT,
            },
        ]
    )


@pytest.fixture
def fake_instructor_names():
    """Canvas lookup results containing only Dana Sample."""
    return pd.DataFrame(
        [{"sis_id": "300001", "name": "Dana Sample", "last_name": "Sample", "first_name": "Dana"}]
    )


def test_output_has_the_exact_target_columns_in_order(fake_request_rows, fake_instructor_names):
    """The output has exactly the IASystems Request List columns, in order."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    assert list(result.columns) == REQUEST_LIST_COLUMNS


def test_course_type_is_mapped_to_the_numeric_code(fake_request_rows, fake_instructor_names):
    """Online maps to CourseType 2 and On-Ground to 1."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    by_course = result.set_index("CourseAbbrev")

    assert by_course.loc["BIO", "CourseType"] == 2
    assert by_course.loc["PSY", "CourseType"] == 1


def test_instructor_name_is_joined_in(fake_request_rows, fake_instructor_names):
    """LastName/FirstName come from the Canvas lookup, matched by instructor ID."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    bio = result[result["CourseAbbrev"] == "BIO"].iloc[0]

    assert bio["LastName"] == "Sample"
    assert bio["FirstName"] == "Dana"


def test_unmatched_instructor_leaves_name_blank_not_crashed(fake_request_rows, fake_instructor_names):
    """An instructor Canvas didn't know leaves the name columns blank."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    psy = result[result["CourseAbbrev"] == "PSY"].iloc[0]

    assert pd.isna(psy["LastName"])
    assert pd.isna(psy["FirstName"])


def test_course_id_is_the_sis_id(fake_request_rows, fake_instructor_names):
    """CourseID is the section's SIS_ID."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    bio = result[result["CourseAbbrev"] == "BIO"].iloc[0]

    assert bio["CourseID"] == "202610-BIO-122-OL-A"


def test_dates_are_computed_from_begin_and_end(fake_request_rows, fake_instructor_names):
    """Open/Close/Reports dates are computed from the section's begin and end dates."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    bio = result[result["CourseAbbrev"] == "BIO"].iloc[0]

    assert bio["CloseDate"] == pd.Timestamp("2026-12-09")
    assert bio["OpenDate"] == pd.Timestamp("2026-11-27")
    assert bio["ReportsAvailable"] == pd.Timestamp("2026-12-21")


def test_missing_begin_end_dates_leave_date_columns_blank(fake_request_rows, fake_instructor_names):
    """A section with no begin/end dates gets blank date columns."""
    result = assemble_request_list(fake_request_rows, fake_instructor_names)
    psy = result[result["CourseAbbrev"] == "PSY"].iloc[0]

    assert pd.isna(psy["OpenDate"])
    assert pd.isna(psy["CloseDate"])
    assert pd.isna(psy["ReportsAvailable"])
