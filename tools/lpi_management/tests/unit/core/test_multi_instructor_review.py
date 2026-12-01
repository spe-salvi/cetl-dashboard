"""Ported from the reference's tests/core/test_multi_instructor_review.py. History fixtures use str CRS_NUMBER, matching load_one_term_file's real output."""
import io

import pandas as pd
import pytest

from tools.lpi_management.ingestion.eval_history import load_evaluation_history
from tools.lpi_management.core.multi_instructor_review import (
    MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS,
    enrich_multi_instructor_review,
)


@pytest.fixture
def fake_multi_instructor_rows():
    """Two co-instructors on an on-ground BIO 404 section plus one online BIO 122 row."""
    return pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-404-C", "Abbreviation": "BIO", "Number": 404,
                "Section": "C", "INSTRCTR_ID_NUM": 111, "LAST_NAME": "Kuebler",
                "FIRST_NAME": "Daniel", "LOAD_PERCENTAGE": 60, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            },
            {
                "SIS_ID": "202610-BIO-404-C", "Abbreviation": "BIO", "Number": 404,
                "Section": "C", "INSTRCTR_ID_NUM": 222, "LAST_NAME": "Perozich",
                "FIRST_NAME": "John", "LOAD_PERCENTAGE": 40, "LEAD_INSTRCTR_FLG": "N",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            },
            {
                "SIS_ID": "202610-BIO-122-OL-A", "Abbreviation": "BIO", "Number": 122,
                "Section": "OL A", "INSTRCTR_ID_NUM": 333, "LAST_NAME": "Sample",
                "FIRST_NAME": "Dana", "LOAD_PERCENTAGE": 50, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            },
        ]
    )


@pytest.fixture
def fake_history():
    """History rows giving each BIO 404 co-instructor a different Form, shaped like load_one_term_file's output."""
    return pd.DataFrame(
        [
            {
                "InstructorID": "111", "CRS_ABBREV": "BIO", "CRS_NUMBER": "404",
                "MODALITY": "On-Ground", "Form": "HISTORY_FORM", "SORT_KEY": 1, "Section": "A",
            },
            {
                "InstructorID": "222", "CRS_ABBREV": "BIO", "CRS_NUMBER": "404",
                "MODALITY": "On-Ground", "Form": "PEROZICH_FORM", "SORT_KEY": 1, "Section": "A",
            },
        ]
    )


@pytest.fixture
def nat_sci_core_codes():
    """A Nat Sci Core list containing only BIO 122."""
    return {"BIO 122"}


def test_online_row_gets_the_nat_sci_core_form(fake_multi_instructor_rows, nat_sci_core_codes, fake_history):
    """An online review row in the Nat Sci Core list is suggested L15."""
    result = enrich_multi_instructor_review(fake_multi_instructor_rows, nat_sci_core_codes, fake_history)
    sample = result[result["LAST_NAME"] == "Sample"].iloc[0]

    assert sample["Form"] == "L15"


def test_on_ground_row_matches_its_own_instructors_history(fake_multi_instructor_rows, nat_sci_core_codes, fake_history):
    """An on-ground review row gets the Form from its own instructor's history."""
    result = enrich_multi_instructor_review(fake_multi_instructor_rows, nat_sci_core_codes, fake_history)
    kuebler = result[result["LAST_NAME"] == "Kuebler"].iloc[0]

    assert kuebler["Form"] == "HISTORY_FORM"


def test_co_instructors_are_matched_against_their_own_history_separately(
    fake_multi_instructor_rows, nat_sci_core_codes, fake_history
):
    """Two co-instructors on one section can be suggested different Forms."""
    result = enrich_multi_instructor_review(fake_multi_instructor_rows, nat_sci_core_codes, fake_history)
    kuebler = result[result["LAST_NAME"] == "Kuebler"].iloc[0]
    perozich = result[result["LAST_NAME"] == "Perozich"].iloc[0]

    assert kuebler["Form"] == "HISTORY_FORM"
    assert perozich["Form"] == "PEROZICH_FORM"


def test_instructor_with_no_history_falls_through_to_no_match_form(nat_sci_core_codes):
    """An instructor and course with no history are suggested "X"."""
    rows = pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-404-C", "Abbreviation": "BIO", "Number": 404,
                "Section": "C", "INSTRCTR_ID_NUM": 999, "LAST_NAME": "Nobody",
                "FIRST_NAME": "New", "LOAD_PERCENTAGE": 100, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            }
        ]
    )
    empty_history = pd.DataFrame(columns=["InstructorID", "CRS_ABBREV", "CRS_NUMBER", "MODALITY", "Form", "SORT_KEY", "Section"])

    result = enrich_multi_instructor_review(rows, nat_sci_core_codes, empty_history)

    assert result.iloc[0]["Form"] == "X"


def test_dates_are_computed_per_row(fake_multi_instructor_rows, nat_sci_core_codes, fake_history):
    """Each review row gets the same evaluation dates a single-instructor section would."""
    result = enrich_multi_instructor_review(fake_multi_instructor_rows, nat_sci_core_codes, fake_history)
    kuebler = result[result["LAST_NAME"] == "Kuebler"].iloc[0]

    assert kuebler["CloseDate"] == pd.Timestamp("2026-12-04")
    assert kuebler["OpenDate"] == pd.Timestamp("2026-11-22")
    assert kuebler["ReportsAvailable"] == pd.Timestamp("2026-12-21")


def test_output_has_the_expected_columns(fake_multi_instructor_rows, nat_sci_core_codes, fake_history):
    """The review table has exactly the documented columns, in order."""
    result = enrich_multi_instructor_review(fake_multi_instructor_rows, nat_sci_core_codes, fake_history)

    assert list(result.columns) == MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS


def test_empty_input_returns_empty_with_correct_columns(nat_sci_core_codes, fake_history):
    """No multi-instructor rows gives an empty table that still has every column."""
    empty = pd.DataFrame(columns=[
        "SIS_ID", "Abbreviation", "Number", "Section", "INSTRCTR_ID_NUM",
        "LAST_NAME", "FIRST_NAME", "LOAD_PERCENTAGE", "LEAD_INSTRCTR_FLG",
        "FIRST_BEGIN_DTE", "LAST_END_DTE",
    ])
    result = enrich_multi_instructor_review(empty, nat_sci_core_codes, fake_history)

    assert len(result) == 0
    assert list(result.columns) == MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS


def test_review_row_matches_history_loaded_from_a_real_csv(nat_sci_core_codes):
    """Regression: an int course Number from Excel still matches history's str CRS_NUMBER read from CSV."""
    rows = pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-404-C", "Abbreviation": "BIO", "Number": 404,
                "Section": "C", "INSTRCTR_ID_NUM": 61288, "LAST_NAME": "Kuebler",
                "FIRST_NAME": "Daniel", "LOAD_PERCENTAGE": 20, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            }
        ]
    )
    csv = io.StringIO(
        "Term,Year,InstructorID,CourseAbbrev,CourseNumber,Section,Form\n"
        "Fall On-Ground,2025,61288,BIO,404,A,HISTORY_FORM\n"
    )
    history = load_evaluation_history([("evaluation_list_Fa25.csv", csv)])

    result = enrich_multi_instructor_review(rows, nat_sci_core_codes, history)

    assert result.iloc[0]["Form"] == "HISTORY_FORM"


def test_review_row_with_padded_abbreviation_still_gets_online_form(nat_sci_core_codes, fake_history):
    """Stray spaces around Abbreviation/Number don't stop an online row from matching the Nat Sci Core list."""
    rows = pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-122-OL-A", "Abbreviation": "BIO ", "Number": " 122",
                "Section": "OL A", "INSTRCTR_ID_NUM": 333, "LAST_NAME": "Sample",
                "FIRST_NAME": "Dana", "LOAD_PERCENTAGE": 50, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.Timestamp("2026-08-24"), "LAST_END_DTE": pd.Timestamp("2026-12-11"),
            }
        ]
    )

    result = enrich_multi_instructor_review(rows, nat_sci_core_codes, fake_history)

    assert result.iloc[0]["Form"] == "L15"


def test_section_is_rederived_from_sis_id_overwriting_the_raw_column(nat_sci_core_codes, fake_history):
    """A blank raw Section (the pandas "NA" bug) is replaced by the suffix parsed from SIS_ID."""
    rows = pd.DataFrame(
        [
            {
                "SIS_ID": "202610-BIO-237-NA", "Abbreviation": "BIO", "Number": 237,
                "Section": "", "INSTRCTR_ID_NUM": 111, "LAST_NAME": "Night",
                "FIRST_NAME": "Owl", "LOAD_PERCENTAGE": 50, "LEAD_INSTRCTR_FLG": "Y",
                "FIRST_BEGIN_DTE": pd.NaT, "LAST_END_DTE": pd.NaT,
            }
        ]
    )

    result = enrich_multi_instructor_review(rows, nat_sci_core_codes, fake_history)

    assert result.iloc[0]["Section"] == "NA"
    assert pd.isna(result.iloc[0]["CloseDate"])
