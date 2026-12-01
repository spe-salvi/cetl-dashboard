"""Ported from the reference's tests/core/test_form_matching.py, unchanged (module import path only)."""
import pandas as pd
import pytest

from tools.lpi_management.core.form_matching import assign_form_from_history, fill_on_ground_and_hybrid_forms
from tools.lpi_management.ingestion.eval_history import load_evaluation_history

HISTORY_COLUMNS = [
    "SORT_KEY", "InstructorID", "CRS_ABBREV", "CRS_NUMBER", "MODALITY", "Section", "Form",
]


@pytest.fixture
def fake_history():
    """A small history table with an older and newer Form for one professor and two sections of another course."""
    rows = [
        [20250, 111, "PSY", 307, "On-Ground", "A", "OLD_FORM"],
        [20252, 111, "PSY", 307, "On-Ground", "A", "CORRECT_FORM"],
        [20252, 999, "ACC", 304, "On-Ground", "B", "WRONG_SECTION"],
        [20252, 999, "ACC", 304, "On-Ground", "A", "EARLIEST_SECTION"],
    ]
    return pd.DataFrame(rows, columns=HISTORY_COLUMNS)


def test_pass_1_uses_the_most_recent_same_professor_match(fake_history):
    """Pass 1 picks the professor's most recent Form, not the first row found."""
    section = pd.Series(
        {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "PSY", "CRS_NUMBER": 307, "MODALITY": "On-Ground"}
    )
    assert assign_form_from_history(section, fake_history) == "CORRECT_FORM"


def test_pass_2_falls_back_to_same_course_different_professor(fake_history):
    """With no professor match, pass 2 uses the course's most recent term and its earliest section."""
    section = pd.Series(
        {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "ACC", "CRS_NUMBER": 304, "MODALITY": "On-Ground"}
    )
    assert assign_form_from_history(section, fake_history) == "EARLIEST_SECTION"


def test_no_history_at_all_falls_through_to_x(fake_history):
    """A course with no history gets the NO_MATCH_FORM "X"."""
    section = pd.Series(
        {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "BIO", "CRS_NUMBER": 999, "MODALITY": "On-Ground"}
    )
    assert assign_form_from_history(section, fake_history) == "X"


def test_missing_instructor_id_skips_pass_1_not_crashed(fake_history):
    """A blank instructor ID skips straight to the same-course pass."""
    section = pd.Series(
        {"LEAD_INSTRUCTR_ID": None, "CRS_ABBREV": "ACC", "CRS_NUMBER": 304, "MODALITY": "On-Ground"}
    )
    assert assign_form_from_history(section, fake_history) == "EARLIEST_SECTION"


def test_hybrid_section_does_not_match_on_ground_history(fake_history):
    """History only counts when the modality matches, so a Hybrid PSY 307 doesn't reuse the On-Ground Form."""
    section = pd.Series(
        {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "PSY", "CRS_NUMBER": 307, "MODALITY": "Hybrid"}
    )
    assert assign_form_from_history(section, fake_history) == "X"


def test_fill_leaves_online_forms_alone_and_fills_the_rest(fake_history):
    """fill_on_ground_and_hybrid_forms only touches On-Ground/Hybrid rows."""
    rows = pd.DataFrame(
        [
            {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "BIO", "CRS_NUMBER": 122, "MODALITY": "Online", "FORM": "L15"},
            {"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "PSY", "CRS_NUMBER": 307, "MODALITY": "On-Ground", "FORM": None},
            {"LEAD_INSTRUCTR_ID": 5.0, "CRS_ABBREV": "ZZZ", "CRS_NUMBER": 1, "MODALITY": "Hybrid", "FORM": None},
        ]
    )
    result = fill_on_ground_and_hybrid_forms(rows, fake_history)
    assert list(result["FORM"]) == ["L15", "CORRECT_FORM", "X"]
    assert pd.isna(rows.loc[1, "FORM"])  # input isn't modified in place


def test_fill_with_empty_history_gives_x_to_every_on_ground_row():
    """With no history files at all, every On-Ground/Hybrid row gets "X"."""
    rows = pd.DataFrame(
        [{"LEAD_INSTRUCTR_ID": 111.0, "CRS_ABBREV": "PSY", "CRS_NUMBER": "307", "MODALITY": "On-Ground", "FORM": None}]
    )
    result = fill_on_ground_and_hybrid_forms(rows, load_evaluation_history([]))
    assert list(result["FORM"]) == ["X"]
