"""Ported from the reference's tests/test_excel_io.py, no logic changes."""

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from tools.portfolio_provisioning.excel_io import read_requests, write_report
from tools.portfolio_provisioning.models import ProvisionRequest, ProvisionResult, SubAccount, UserCandidate


def _make_input(tmp_path: Path, rows, headers=("Professor", "Department")) -> Path:
    """Write a one-sheet workbook with the given headers and rows and return its path."""
    wb = Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    path = tmp_path / "input.xlsx"
    wb.save(path)
    return path


def test_read_requests_basic(tmp_path):
    """Each data row becomes a ProvisionRequest with the cell text as its queries."""
    path = _make_input(tmp_path, [
        ["John Smith", "History"],
        ["jane@school.edu", "Chemistry"],
    ])
    requests, skipped = read_requests(path)
    assert len(requests) == 2
    assert requests[0] == ProvisionRequest(professor_query="John Smith", department_query="History")
    assert requests[1].professor_query == "jane@school.edu"
    assert skipped == []


def test_read_requests_skips_blank_rows(tmp_path):
    """Rows with a blank Professor or Department are skipped and named by row number."""
    path = _make_input(tmp_path, [
        ["John Smith", "History"],
        [None, None],
        ["", ""],
        ["Jane Doe", "Chemistry"],
    ])
    requests, skipped = read_requests(path)
    assert len(requests) == 2
    assert len(skipped) == 2
    assert "Row 3" in skipped[0]
    assert "Row 4" in skipped[1]


def test_read_requests_header_case_insensitive(tmp_path):
    """Header names match regardless of case and surrounding spaces."""
    path = _make_input(tmp_path, [["John Smith", "History"]], headers=("professor ", " DEPARTMENT"))
    requests, skipped = read_requests(path)
    assert len(requests) == 1


def test_read_requests_missing_column_raises(tmp_path):
    """A sheet without Professor and Department headers is rejected."""
    path = _make_input(tmp_path, [["John Smith", "History"]], headers=("Name", "Dept"))
    with pytest.raises(ValueError, match="missing required column"):
        read_requests(path)


def test_read_requests_overrides(tmp_path):
    """Values in the two override columns become the request's override IDs."""
    wb = Workbook()
    ws = wb.active
    ws.append(["Professor", "Department", "User ID Override", "Sub Account ID Override"])
    ws.append(["John Smith", "History", 42, 7])
    path = tmp_path / "input.xlsx"
    wb.save(path)

    requests, skipped = read_requests(path)
    assert requests[0].user_id_override == 42
    assert requests[0].sub_account_id_override == 7


def test_read_requests_professor_mode_id(tmp_path):
    """In professor ID mode the Professor cell becomes the user ID override."""
    path = _make_input(tmp_path, [[12345, "History"]])
    requests, skipped = read_requests(path, professor_mode="id")
    assert requests[0].user_id_override == 12345
    assert requests[0].professor_query == "12345"
    assert requests[0].sub_account_id_override is None


def test_read_requests_department_mode_id(tmp_path):
    """In department ID mode the Department cell becomes the sub-account override."""
    path = _make_input(tmp_path, [["John Smith", 99]])
    requests, skipped = read_requests(path, department_mode="id")
    assert requests[0].sub_account_id_override == 99
    assert requests[0].user_id_override is None


def test_read_requests_id_mode_handles_float_cell(tmp_path):
    """A float cell like 12345.0 from Excel is read as the ID 12345."""
    wb = Workbook()
    ws = wb.active
    ws.append(["Professor", "Department"])
    ws.append([12345.0, "History"])
    path = tmp_path / "input.xlsx"
    wb.save(path)

    requests, skipped = read_requests(path, professor_mode="id")
    assert requests[0].user_id_override == 12345


def test_read_requests_id_mode_invalid_value_raises(tmp_path):
    """A non-numeric value in an ID-mode column is rejected with its row number."""
    path = _make_input(tmp_path, [["not-a-number", "History"]])
    with pytest.raises(ValueError, match="Row 2"):
        read_requests(path, professor_mode="id")


def test_read_requests_explicit_override_wins_over_id_mode(tmp_path):
    """An explicit override column value beats the ID-mode column value."""
    wb = Workbook()
    ws = wb.active
    ws.append(["Professor", "Department", "User ID Override"])
    ws.append([11111, "History", 22222])
    path = tmp_path / "input.xlsx"
    wb.save(path)

    requests, skipped = read_requests(path, professor_mode="id")
    assert requests[0].user_id_override == 22222


def test_read_requests_all_rows_blank_raises(tmp_path):
    """A sheet where every row is blank is rejected rather than starting an empty run."""
    path = _make_input(tmp_path, [[None, None], ["", ""]])
    with pytest.raises(ValueError, match="every one is missing"):
        read_requests(path)


def test_read_requests_from_bytesio(tmp_path):
    """The API route reads an upload into a BytesIO — read_requests must accept a file-like object, not just a path."""
    import io
    path = _make_input(tmp_path, [["John Smith", "History"]])
    buf = io.BytesIO(path.read_bytes())
    requests, skipped = read_requests(buf)
    assert len(requests) == 1


def test_write_report_roundtrip(tmp_path):
    """The disk report has a Status column, one row per result, and candidates in Detail."""
    results = [
        ProvisionResult(
            request=ProvisionRequest(professor_query="John Smith", department_query="History"),
            user=UserCandidate(id=1, name="John Smith", email="jsmith@school.edu", login_id="jsmith", sis_user_id=None),
            sub_account=SubAccount(id=5, name="History", parent_account_id=1),
            course_id=999, course_code="P-SMITH-PORT", success=True,
        ),
        ProvisionResult(
            request=ProvisionRequest(professor_query="Ambiguous Name", department_query="Hist"),
            needs_review=True, error="Professor 'Ambiguous Name' is ambiguous.",
            candidates=["Ambiguous Name A (a@x.edu)", "Ambiguous Name B (b@x.edu)"],
        ),
    ]
    out_path = tmp_path / "results.xlsx"
    write_report(results, out_path)
    assert out_path.exists()

    wb = load_workbook(out_path)
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert "Status" in header
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    assert rows[0][2] == "success"
    assert rows[1][2] == "needs review"
    assert "Ambiguous Name A" in rows[1][7]
    assert "Ambiguous Name B" in rows[1][7]


def test_read_requests_rejects_non_xlsx_upload():
    """A file that isn't an xlsx (e.g. a CSV renamed) raises ValueError instead of an openpyxl/zip error."""
    import io
    with pytest.raises(ValueError, match="couldn't be read as an Excel workbook"):
        read_requests(io.BytesIO(b"Professor,Department\nJohn,History\n"))


def test_read_requests_header_only_raises(tmp_path):
    """A sheet with headers but no data rows is rejected."""
    path = _make_input(tmp_path, [])
    with pytest.raises(ValueError, match="no data rows"):
        read_requests(path)


def test_read_requests_trims_cell_text_and_keeps_unicode(tmp_path):
    """Cell text is trimmed and non-ASCII names pass through unchanged."""
    path = _make_input(tmp_path, [["  José Núñez  ", " Théologie "]])
    requests, _ = read_requests(path)
    assert requests[0].professor_query == "José Núñez"
    assert requests[0].department_query == "Théologie"


def test_read_requests_accepts_snake_case_override_headers(tmp_path):
    """The override columns may also be spelled user_id_override / sub_account_id_override."""
    path = _make_input(tmp_path, [["A", "B", "3", "4"]],
                       headers=("Professor", "Department", "user_id_override", "sub_account_id_override"))
    requests, _ = read_requests(path)
    assert (requests[0].user_id_override, requests[0].sub_account_id_override) == (3, 4)


def test_read_requests_bad_override_value_names_row_and_column(tmp_path):
    """A non-numeric override value is rejected with its row number and column name."""
    path = _make_input(tmp_path, [["A", "B", "abc"]], headers=("Professor", "Department", "User ID Override"))
    with pytest.raises(ValueError, match="Row 2.*User ID Override"):
        read_requests(path)


def test_report_from_rows_has_headers_rows_and_status_colors():
    """The download report built from job report_rows has the expected sheet, headers, values and fills."""
    import io
    from tools.portfolio_provisioning.excel_io import write_report_from_rows_to_buffer

    buffer = write_report_from_rows_to_buffer([
        {"professor_query": "John", "department_query": "History", "status": "success",
         "resolved_user": "John Smith", "resolved_department": "History",
         "course_code": "P-jsmith", "course_id": 999, "detail": ""},
        {"professor_query": "Smith", "department_query": "History", "status": "needs review",
         "resolved_user": "", "resolved_department": "", "course_code": "", "course_id": "",
         "detail": "ambiguous\nCandidates: A; B"},
        {"professor_query": "X", "department_query": "Y", "status": "weird"},
    ])
    ws = load_workbook(io.BytesIO(buffer.getvalue())).active
    assert ws.title == "Results"
    assert [c.value for c in ws[1]] == [
        "Professor (input)", "Department (input)", "Status", "Resolved User",
        "Resolved Department", "Course Code", "Course ID", "Detail",
    ]
    assert [c.value for c in ws[2]][:7] == ["John", "History", "success", "John Smith", "History", "P-jsmith", 999]
    assert ws["H3"].value == "ambiguous\nCandidates: A; B"
    assert ws["A2"].fill.start_color.rgb.endswith("C6EFCE")
    assert ws["A3"].fill.start_color.rgb.endswith("FFEB9C")
    # An unrecognised status is coloured like a failure rather than crashing.
    assert ws["A4"].fill.start_color.rgb.endswith("FFC7CE")


def test_report_from_no_rows_is_header_only():
    """A batch with no rows still downloads a valid workbook containing just the header."""
    import io
    from tools.portfolio_provisioning.excel_io import write_report_from_rows_to_buffer

    ws = load_workbook(io.BytesIO(write_report_from_rows_to_buffer([]).getvalue())).active
    assert ws.max_row == 1
