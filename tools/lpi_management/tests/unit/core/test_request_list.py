"""
Ported from the reference's tests/core/test_request_list.py. build_request_rows()'s
signature changed from (section_master_path, nat_sci_core_path) to
(section_master_result, nat_sci_core_codes) -- it now takes an
already-loaded SectionMasterResult and code set, since routes.py loads
both uploads itself before calling into pipeline.py (see
core/request_list.py's module docstring). Fixtures below build the
SectionMasterResult via ingestion.section_master.load_section_master()
on a real xlsx fixture, same as before, and pass the Nat Sci Core codes
set directly rather than a path.
"""
import pandas as pd
import pytest

from tools.lpi_management.core.request_list import (
    assign_online_form,
    build_request_rows,
    create_section_sis_id,
    load_nat_sci_core_codes,
)
from tools.lpi_management.ingestion.section_master import load_section_master

SECTION_MASTER_COLUMNS = [
    "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
    "Section", "LEAD_INSTRUCTR_ID",
]


@pytest.fixture
def fake_input_files(tmp_path):
    """Write a four-section Section Master and a one-course Nat Sci Core list to tmp_path."""
    section_master_rows = [
        [2026, 10, None, "202610-BIO-122-OL-A", "BIO", 122, "OL A", 111111],
        [2026, 10, None, "202610-ACC-304-OL-A", "ACC", 304, "OL A", 222222],
        [2026, 10, None, "202610-ACC-304-HY-A", "ACC", 304, "HY A", 333333],
        [2026, 10, None, "202610-PSY-307-A", "PSY", 307, "A", 444444],
    ]
    section_master_df = pd.DataFrame(section_master_rows, columns=SECTION_MASTER_COLUMNS)
    section_master_path = tmp_path / "fake_section_master.xlsx"
    section_master_df.to_excel(section_master_path, index=False, sheet_name="Sheet1")

    nat_sci_core_df = pd.DataFrame(
        [{"crs_comp1": "BIO", "crs_comp2": "122"}]
    )
    nat_sci_core_path = tmp_path / "fake_nat_sci_core.xlsx"
    nat_sci_core_df.to_excel(nat_sci_core_path, index=False)

    return section_master_path, nat_sci_core_path


def _build(section_master_path, nat_sci_core_path):
    """Load both fixture files and run build_request_rows on them."""
    section_master_result = load_section_master(section_master_path)
    nat_sci_core_codes = load_nat_sci_core_codes(nat_sci_core_path)
    return build_request_rows(section_master_result, nat_sci_core_codes)


def test_build_request_rows_end_to_end(fake_input_files):
    """Online sections get L15/L9 by the Nat Sci Core list; Hybrid and On-Ground are left for history matching."""
    section_master_path, nat_sci_core_path = fake_input_files
    result = _build(section_master_path, nat_sci_core_path).rows

    assert len(result) == 4
    by_course = result.set_index("CRS_ABBREV")

    bio = by_course.loc["BIO"]
    assert bio["MODALITY"] == "Online"
    assert bio["FORM"] == "L15"
    assert bio["SIS_ID"] == "202610-BIO-122-OL-A"
    assert bio["SECTION"] == "OL A"

    acc_rows = result[result["CRS_ABBREV"] == "ACC"]
    assert len(acc_rows) == 2

    acc_online = acc_rows[acc_rows["MODALITY"] == "Online"].iloc[0]
    assert acc_online["FORM"] == "L9"

    acc_hybrid = acc_rows[acc_rows["MODALITY"] == "Hybrid"].iloc[0]
    assert pd.isna(acc_hybrid["FORM"])

    psy = by_course.loc["PSY"]
    assert psy["MODALITY"] == "On-Ground"
    assert psy["SECTION"] == "A"
    assert pd.isna(psy["FORM"])


def test_ar_section_is_flagged_for_current_term(fake_input_files, caplog):
    """An AR (special arrangement) section stays On-Ground and logs a review warning."""
    section_master_path, nat_sci_core_path = fake_input_files

    df = pd.read_excel(section_master_path, sheet_name="Sheet1")
    ar_row = df.iloc[0].copy()
    ar_row["SIS_ID"] = "202610-PHL-999-AR"
    ar_row["Abbreviation"] = "PHL"
    ar_row["Number"] = 999
    ar_row["Section"] = "AR"
    df = pd.concat([df, pd.DataFrame([ar_row])], ignore_index=True)
    df.to_excel(section_master_path, index=False, sheet_name="Sheet1")

    with caplog.at_level("WARNING"):
        result = _build(section_master_path, nat_sci_core_path).rows

    phl = result[result["CRS_ABBREV"] == "PHL"].iloc[0]
    assert phl["MODALITY"] == "On-Ground"
    assert any("special arrangement" in message for message in caplog.messages)


def test_night_class_section_is_na_not_blank(fake_input_files):
    """A night-class section keeps "NA" as its Section instead of turning blank."""
    section_master_path, nat_sci_core_path = fake_input_files

    df = pd.read_excel(section_master_path, sheet_name="Sheet1")
    night_row = df.iloc[0].copy()
    night_row["SIS_ID"] = "202610-CSL-504-NA"
    night_row["Abbreviation"] = "CSL"
    night_row["Number"] = 504
    night_row["Section"] = "NA"
    df = pd.concat([df, pd.DataFrame([night_row])], ignore_index=True)
    df.to_excel(section_master_path, index=False, sheet_name="Sheet1")

    result = _build(section_master_path, nat_sci_core_path).rows

    csl = result[result["CRS_ABBREV"] == "CSL"].iloc[0]
    assert csl["SECTION"] == "NA"
    assert csl["MODALITY"] == "On-Ground"


def test_multi_part_section_suffix_is_space_joined(fake_input_files):
    """A multi-part suffix like GA-1 becomes "GA 1"."""
    section_master_path, nat_sci_core_path = fake_input_files

    df = pd.read_excel(section_master_path, sheet_name="Sheet1")
    ga_row = df.iloc[0].copy()
    ga_row["SIS_ID"] = "202610GA-PHL-113-GA-1"
    ga_row["Abbreviation"] = "PHL"
    ga_row["Number"] = 113
    ga_row["Section"] = "GA 1"
    df = pd.concat([df, pd.DataFrame([ga_row])], ignore_index=True)
    df.to_excel(section_master_path, index=False, sheet_name="Sheet1")

    result = _build(section_master_path, nat_sci_core_path).rows

    phl = result[result["CRS_ABBREV"] == "PHL"].iloc[0]
    assert phl["SECTION"] == "GA 1"


def test_multi_instructor_section_is_excluded_and_passed_through(tmp_path):
    """A co-taught section is left out of the rows and passed through for review."""
    columns = [
        "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
        "Section", "LEAD_INSTRUCTR_ID", "INSTRCTR_ID_NUM", "LAST_NAME",
        "FIRST_NAME", "LOAD_PERCENTAGE", "LEAD_INSTRCTR_FLG",
    ]
    rows = [
        [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, 61288, "Kuebler", "Daniel", 20, "Y"],
        [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, 46354, "Perozich", "John", 15, "N"],
        [2026, 10, None, "202610-PSY-307-A", "PSY", 307, "A", 111, 111, "Smith", "Jane", 100, "Y"],
    ]
    df = pd.DataFrame(rows, columns=columns)
    section_master_path = tmp_path / "fake_section_master.xlsx"
    df.to_excel(section_master_path, index=False, sheet_name="Sheet1")

    nat_sci_core_path = tmp_path / "fake_nat_sci_core.xlsx"
    pd.DataFrame([{"crs_comp1": "BIO", "crs_comp2": "122"}]).to_excel(nat_sci_core_path, index=False)

    result = _build(section_master_path, nat_sci_core_path)

    assert "202610-BIO-404-C" not in result.rows["SIS_ID"].values
    assert "202610-PSY-307-A" in result.rows["SIS_ID"].values
    assert set(result.multi_instructor_rows["LAST_NAME"]) == {"Kuebler", "Perozich"}


def _nat_sci_core_file(tmp_path, rows):
    """Write a Nat Sci Core workbook with the given crs_comp1/crs_comp2 rows."""
    path = tmp_path / "nsc.xlsx"
    pd.DataFrame(rows, columns=["crs_comp1", "crs_comp2"]).to_excel(path, index=False)
    return path


def test_nat_sci_core_codes_are_subject_space_number(tmp_path):
    """Each row becomes a "SUBJ NUM" code, with stray spaces trimmed."""
    path = _nat_sci_core_file(tmp_path, [["BIO", 122], [" PHY ", 105]])
    assert load_nat_sci_core_codes(path) == {"BIO 122", "PHY 105"}


def test_nat_sci_core_blank_row_does_not_turn_numbers_into_floats(tmp_path):
    """Regression: a blank row is skipped and doesn't make every code read like "BIO 122.0"."""
    path = _nat_sci_core_file(tmp_path, [["BIO", 122], [None, None], ["PHY", 105]])
    assert load_nat_sci_core_codes(path) == {"BIO 122", "PHY 105"}


def test_nat_sci_core_text_course_numbers_are_kept(tmp_path):
    """Course numbers stored as text (e.g. "105L") are kept as written."""
    path = _nat_sci_core_file(tmp_path, [["PHY", "105L"]])
    assert load_nat_sci_core_codes(path) == {"PHY 105L"}


def test_nat_sci_core_missing_columns_raises(tmp_path):
    """A workbook without crs_comp1/crs_comp2 raises, which routes.py turns into a 422."""
    path = tmp_path / "wrong.xlsx"
    pd.DataFrame([{"subject": "BIO", "number": 122}]).to_excel(path, index=False)
    with pytest.raises(KeyError):
        load_nat_sci_core_codes(path)


def test_online_course_not_in_nat_sci_core_gets_l9():
    """assign_online_form gives L15 only for listed courses and L9 otherwise."""
    assert assign_online_form("BIO", "122", {"BIO 122"}) == "L15"
    assert assign_online_form("ACC", "304", {"BIO 122"}) == "L9"


def test_create_section_sis_id_collapses_course_code_spacing():
    """The kept-for-reference SIS_ID builder dash-joins a padded course code."""
    assert create_section_sis_id("2026", "10", "", "ACC  304  HY   B") == "202610-ACC-304-HY-B"
    assert create_section_sis_id("2026", "10", "GA", "PHL 113 GA 1") == "202610GA-PHL-113-GA-1"


def test_sis_id_without_course_marker_falls_back_to_section_column(tmp_path, caplog):
    """If SIS_ID doesn't contain -ABBR-NUM-, the raw Section column is used and a warning logged."""
    rows = [[2026, 10, None, "WEIRD-ID", "BIO", 122, "OL A", 111]]
    path = tmp_path / "sm.xlsx"
    pd.DataFrame(rows, columns=SECTION_MASTER_COLUMNS).to_excel(path, index=False, sheet_name="Sheet1")
    with caplog.at_level("WARNING"):
        result = build_request_rows(load_section_master(path), set()).rows
    assert result.iloc[0]["SECTION"] == "OL A"
    assert result.iloc[0]["MODALITY"] == "Online"
    assert any("Couldn't find" in m for m in caplog.messages)
