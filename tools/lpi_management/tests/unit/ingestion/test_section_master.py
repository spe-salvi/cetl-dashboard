"""
Ported from the reference's tests/ingestion/test_section_master.py.
load_section_master() takes a file-like/path object either way (pandas'
read_excel accepts a Path directly), so these fixtures are unchanged.
"""
import pandas as pd
import pytest

from tools.lpi_management.ingestion.section_master import load_section_master

SECTION_MASTER_COLUMNS = [
    "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "SIS_ID_parent",
    "Abbreviation", "Number", "Section", "LEAD_INSTRUCTR_ID",
    "X_LISTED_SECTION", "INSTRCTR_ID_NUM", "LAST_NAME", "FIRST_NAME",
    "LOAD_PERCENTAGE", "LEAD_INSTRCTR_FLG",
]


def _write_fixture(tmp_path, rows, filename="fake_section_master.xlsx"):
    """Write the given rows as a Section Master workbook and return its path."""
    df = pd.DataFrame(rows, columns=SECTION_MASTER_COLUMNS)
    path = tmp_path / filename
    df.to_excel(path, index=False, sheet_name="Sheet1")
    return path


def test_same_instructor_repeated_rows_collapse_to_one(tmp_path):
    """Repeated rows for one instructor collapse to a single section, not a review case."""
    rows = [
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert len(result.sections) == 1
    assert len(result.multi_instructor_rows) == 0


def test_no_duplicates_means_no_warning_and_nothing_dropped(tmp_path, caplog):
    """A clean export keeps every section and logs no duplicate warning."""
    rows = [
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
        [2026, 10, None, "202610-BIO-122-OL-A", None, "BIO", 122, "OL A", 444, "P", 444, "Doe", "Sam", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    with caplog.at_level("WARNING"):
        result = load_section_master(path)

    assert len(result.sections) == 2
    assert not any("duplicate row" in message for message in caplog.messages)


def test_multi_instructor_section_is_excluded_from_sections(tmp_path):
    """A section with two distinct instructors is removed from the main sections."""
    rows = [
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 61288, "Kuebler", "Daniel", 20, "Y"],
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 46354, "Perozich", "John", 15, "N"],
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert "202610-BIO-404-C" not in result.sections["SIS_ID"].values
    assert "202610-PSY-307-A" in result.sections["SIS_ID"].values
    assert len(result.sections) == 1


def test_multi_instructor_rows_show_every_instructor_for_review(tmp_path):
    """The review rows list each co-instructor once."""
    rows = [
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 61288, "Kuebler", "Daniel", 20, "Y"],
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 61288, "Kuebler", "Daniel", 20, "Y"],
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 46354, "Perozich", "John", 15, "N"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert len(result.multi_instructor_rows) == 2
    names = set(result.multi_instructor_rows["LAST_NAME"])
    assert names == {"Kuebler", "Perozich"}


def test_multi_instructor_review_lists_the_lead_instructor_first(tmp_path):
    """The lead instructor (flag Y) is listed first in the review rows."""
    rows = [
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 46354, "Perozich", "John", 15, "N"],
        [2026, 10, None, "202610-BIO-404-C", None, "BIO", 404, "C", 61288, "P", 61288, "Kuebler", "Daniel", 20, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert result.multi_instructor_rows.iloc[0]["LAST_NAME"] == "Kuebler"
    assert result.multi_instructor_rows.iloc[0]["LEAD_INSTRCTR_FLG"] == "Y"


def test_no_multi_instructor_sections_means_empty_review_output(tmp_path):
    """With no co-taught sections the review output is empty."""
    rows = [
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)
    assert len(result.multi_instructor_rows) == 0


def test_cross_listed_child_is_dropped_parent_is_kept(tmp_path):
    """A cross-listed child section is dropped and its parent kept."""
    rows = [
        [2026, 10, None, "202610-CAT-601-OL-B", None, "CAT", 601, "OL B", 2752, "P", 2752, "Rice", "Robert", 100, "Y"],
        [2026, 10, None, "202610-THE-643-OL-B", "202610-CAT-601-OL-B", "THE", 643, "OL B", 2752, "C", 2752, "Rice", "Robert", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert len(result.sections) == 1
    assert result.sections.iloc[0]["SIS_ID"] == "202610-CAT-601-OL-B"


def test_a_parent_with_no_children_is_unaffected(tmp_path):
    """An ordinary section with a blank SIS_ID_parent is kept."""
    rows = [
        [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)
    assert len(result.sections) == 1


def test_disagreement_between_the_two_child_flags_is_logged(tmp_path, caplog):
    """SIS_ID_parent and X_LISTED_SECTION disagreeing is logged as a warning."""
    rows = [
        [2026, 10, None, "202610-THE-643-OL-B", "202610-CAT-601-OL-B", "THE", 643, "OL B", 2752, "P", 2752, "Rice", "Robert", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    with caplog.at_level("WARNING"):
        load_section_master(path)

    assert any("disagree" in message for message in caplog.messages)


def test_minimal_export_without_instructor_or_parent_columns_loads(tmp_path):
    """An older export lacking INSTRCTR_ID_NUM and SIS_ID_parent still loads, with nothing held back."""
    columns = ["YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number", "Section", "LEAD_INSTRUCTR_ID"]
    path = tmp_path / "minimal.xlsx"
    pd.DataFrame(
        [[2026, 10, None, "202610-PSY-307-A", "PSY", 307, "A", 111]], columns=columns
    ).to_excel(path, index=False, sheet_name="Sheet1")

    result = load_section_master(path)

    assert list(result.sections["SIS_ID"]) == ["202610-PSY-307-A"]
    assert len(result.multi_instructor_rows) == 0


def test_literal_na_section_is_not_read_as_blank(tmp_path):
    """The night-class Section "NA" survives Excel reading as text."""
    rows = [
        [2026, 10, None, "202610-BIO-237-NA", None, "BIO", 237, "NA", 111, "P", 111, "Smith", "Jane", 100, "Y"],
    ]
    path = _write_fixture(tmp_path, rows)

    result = load_section_master(path)

    assert result.sections.iloc[0]["Section"] == "NA"


def test_without_sheet1_the_first_sheet_is_read(tmp_path):
    """A workbook whose data sheet isn't named Sheet1 is read from its first sheet."""
    row = [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"]
    path = tmp_path / "renamed.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame([row], columns=SECTION_MASTER_COLUMNS).to_excel(writer, index=False, sheet_name="Data")
        pd.DataFrame([{"note": "ignore me"}]).to_excel(writer, index=False, sheet_name="Notes")

    result = load_section_master(path)

    assert result.sections["SIS_ID"].tolist() == ["202610-PSY-307-A"]


def test_sheet1_is_preferred_over_an_earlier_sheet(tmp_path):
    """When Sheet1 exists it is read even if it isn't the first sheet."""
    row = [2026, 10, None, "202610-PSY-307-A", None, "PSY", 307, "A", 111, "P", 111, "Smith", "Jane", 100, "Y"]
    path = tmp_path / "sheet1_second.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame([{"note": "cover page"}]).to_excel(writer, index=False, sheet_name="Cover")
        pd.DataFrame([row], columns=SECTION_MASTER_COLUMNS).to_excel(writer, index=False, sheet_name="Sheet1")

    result = load_section_master(path)

    assert len(result.sections) == 1


def test_sheet_without_sis_id_raises_a_clear_error(tmp_path):
    """The wrong workbook raises a ValueError naming SIS_ID, which routes.py turns into a 422."""
    path = tmp_path / "other_file.xlsx"
    pd.DataFrame([{"crs_comp1": "BIO"}]).to_excel(path, index=False, sheet_name="Data")
    with pytest.raises(ValueError, match="SIS_ID"):
        load_section_master(path)
