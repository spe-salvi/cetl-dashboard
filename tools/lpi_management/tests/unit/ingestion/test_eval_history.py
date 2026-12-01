"""
Ported from the reference's tests/ingestion/test_eval_history.py.
load_one_term_file/load_evaluation_history still accept a plain path
(pandas' read_csv takes a path or a file-like object interchangeably),
so these fixtures are unchanged -- only load_evaluation_history's call
signature changed, from input_dir= to a list of (name, file_obj)/path
tuples (see ingestion/eval_history.py's module docstring for why: no
fixed input_dir in the web version, every history file is an upload).
"""
import pandas as pd
import pytest

from tools.lpi_management.ingestion.eval_history import load_evaluation_history, load_one_term_file

EVAL_COLUMNS = ["Term", "Year", "InstructorID", "CourseAbbrev", "CourseNumber", "Section", "Form"]


@pytest.fixture
def fake_term_file(tmp_path):
    """Write one term's history CSV covering on-ground, hybrid, online, NA, and a UL row."""
    rows = [
        ["Fall On-Ground", 2025, 111, "PSY", 307, "A", "B"],
        ["Fall On-Ground", 2025, 222, "BUS", 208, "HY A", "C"],
        ["Fall On-Ground", 2025, 333, "THE", 607, "OL A", "L9"],
        ["Fall On-Ground", 2025, 444, "CRJ", 280, "NA", "X"],
        ["Fall Online Long", 2025, 555, "ECO", 201, "B", "G"],
        ["SU Long", 2024, 666, "CRJ", 434, "UL", "L9"],
    ]
    df = pd.DataFrame(rows, columns=EVAL_COLUMNS)
    path = tmp_path / "evaluation_list_Fa25.csv"
    df.to_csv(path, index=False)
    return path


def test_modality_comes_from_section_not_term(fake_term_file):
    """Modality is decided by the Section value, even when the Term label says Online."""
    result = load_one_term_file(fake_term_file)
    by_course = result.set_index("CRS_ABBREV")

    assert set(result["CRS_ABBREV"]) == {"PSY", "BUS", "CRJ", "ECO"}

    assert by_course.loc["PSY", "MODALITY"] == "On-Ground"
    assert by_course.loc["BUS", "MODALITY"] == "Hybrid"
    assert by_course.loc["ECO", "MODALITY"] == "On-Ground"  # despite Term saying "Online"


def test_na_section_is_a_night_course_not_a_blank(fake_term_file):
    """An "NA" Section survives CSV reading as a night course."""
    result = load_one_term_file(fake_term_file)
    crj_280 = result[(result["CRS_ABBREV"] == "CRJ") & (result["CRS_NUMBER"] == "280")]

    assert len(crj_280) == 1
    assert crj_280.iloc[0]["Section"] == "NA"
    assert crj_280.iloc[0]["MODALITY"] == "On-Ground"


def test_ar_and_ds_sections_are_on_ground(tmp_path):
    """AR and DS sections are kept as On-Ground history."""
    rows = [
        ["Fall On-Ground", 2025, 111, "PHL", 999, "AR", "X"],
        ["Fall On-Ground", 2025, 222, "MUS", 100, "DS", "A"],
    ]
    df = pd.DataFrame(rows, columns=EVAL_COLUMNS)
    path = tmp_path / "evaluation_list_Fa25.csv"
    df.to_csv(path, index=False)

    result = load_one_term_file(path)
    assert len(result) == 2
    assert (result["MODALITY"] == "On-Ground").all()


def test_load_evaluation_history_concatenates_and_sorts_across_files(tmp_path):
    """Rows from several term files are combined, newest term first."""
    older_rows = [["Fall On-Ground", 2024, 111, "PSY", 307, "A", "OLD_FORM"]]
    newer_rows = [["Fall On-Ground", 2025, 111, "PSY", 307, "A", "NEW_FORM"]]

    older_path = tmp_path / "evaluation_list_Fa24.csv"
    newer_path = tmp_path / "evaluation_list_Fa25.csv"
    pd.DataFrame(older_rows, columns=EVAL_COLUMNS).to_csv(older_path, index=False)
    pd.DataFrame(newer_rows, columns=EVAL_COLUMNS).to_csv(newer_path, index=False)

    history = load_evaluation_history([(older_path.name, older_path), (newer_path.name, newer_path)])

    assert len(history) == 2
    # Most recent first, regardless of which file it came from.
    assert history.iloc[0]["Form"] == "NEW_FORM"
    assert history.iloc[1]["Form"] == "OLD_FORM"


def test_load_evaluation_history_with_no_files_returns_empty_not_crashed():
    """An empty file list shouldn't blow up -- just nothing to match against (history files are optional)."""
    history = load_evaluation_history([])
    assert len(history) == 0
    assert list(history.columns) == [
        "SORT_KEY", "Year", "SEASON", "Term", "InstructorID",
        "CRS_ABBREV", "CRS_NUMBER", "Section", "MODALITY", "Form",
    ]


def test_fall_is_more_recent_than_summer_and_spring_of_the_same_year(tmp_path):
    """Within one year, Fall sorts ahead of Summer, which sorts ahead of Spring."""
    rows = [
        ["Spring On-Ground", 2025, 111, "PSY", 307, "A", "SPRING"],
        ["SU Long", 2025, 111, "PSY", 307, "A", "SUMMER"],
        ["Fall On-Ground", 2025, 111, "PSY", 307, "A", "FALL"],
    ]
    path = tmp_path / "evaluation_list_2025.csv"
    pd.DataFrame(rows, columns=EVAL_COLUMNS).to_csv(path, index=False)

    history = load_evaluation_history([(path.name, path)])

    assert list(history["Form"]) == ["FALL", "SUMMER", "SPRING"]


def test_online_only_form_on_on_ground_looking_section_is_excluded(tmp_path, caplog):
    """A row with an L9/L15 Form is dropped even if its Section looks On-Ground (e.g. "UL")."""
    rows = [
        ["Fall On-Ground", 2025, 111, "PSY", 307, "UL", "L9"],
        ["Fall On-Ground", 2025, 111, "PSY", 308, "A", "B"],
    ]
    path = tmp_path / "evaluation_list_Fa25.csv"
    pd.DataFrame(rows, columns=EVAL_COLUMNS).to_csv(path, index=False)

    with caplog.at_level("WARNING"):
        result = load_one_term_file(path, path.name)

    assert list(result["CRS_NUMBER"]) == ["308"]
    assert any("online-only Form" in m for m in caplog.messages)


def test_course_number_is_read_as_text(fake_term_file):
    """CRS_NUMBER comes out as a string so it compares equal to the Section Master's course numbers."""
    result = load_one_term_file(fake_term_file)
    assert all(isinstance(n, str) for n in result["CRS_NUMBER"])


def test_csv_missing_required_columns_raises(tmp_path):
    """A CSV without the expected columns raises, which the history upload route turns into a 422."""
    path = tmp_path / "broken.csv"
    path.write_text("a,b,c\n1,2,3\n")
    with pytest.raises(KeyError):
        load_one_term_file(path)
