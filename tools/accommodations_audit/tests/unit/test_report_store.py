"""
Unit tests for report_store: saving, reading back, and deleting the stored
approved-accommodations report. Every test uses a temp data directory.
"""

from __future__ import annotations

import io
import json

import openpyxl
import pytest

from tools.accommodations_audit import report_store
from tools.accommodations_audit.gold_standard import GoldStandardFormatError

HEADER = [
    "Request #", "Last Name", "First Name", "Email", "Student ID",
    "Approved", "Semester", "Nonacademic", "Course", "Instructor",
    "Start Date", "End Date", "Semester", "Campus",
    "Requested Accommodation", "Approved",
]


def _xlsx(rows, header=HEADER) -> bytes:
    """Build a report workbook in memory with the given data rows."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _row(student="S1", label="Extended Test Time 2x", course="Intro (THE 115 OL C)"):
    """One approved report row."""
    return [f"R-{student}", "Last", "First", "a@b.edu", student, "Approved", "Fall", "No",
            course, "Prof", None, None, "Fall", "Online", label, None]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Redirect the store to a fresh temp directory and clear its parse cache."""
    monkeypatch.setattr(report_store, "DATA_DIR", tmp_path / "audit")
    monkeypatch.setattr(report_store, "_parse_cache", None)
    return tmp_path / "audit"


def test_nothing_stored_initially():
    """With an empty data dir there is no report info and nothing to load."""
    assert report_store.get_info() is None
    assert report_store.load_stored() is None


def test_save_returns_parse_stats_and_writes_both_files(data_dir):
    """Saving records the filename and row counts, and writes the workbook plus a JSON sidecar."""
    info = report_store.save_report("C:/uploads/Approved.xlsx", _xlsx([_row("S1"), _row("S2", label="Housing")]))

    assert info.filename == "Approved.xlsx"
    assert (info.total_rows, info.approved_rows, info.canvas_relevant_rows) == (2, 2, 1)
    assert (data_dir / report_store.REPORT_FILENAME).exists()
    meta = json.loads((data_dir / report_store.META_FILENAME).read_text(encoding="utf-8"))
    assert meta["filename"] == "Approved.xlsx"
    assert report_store.get_info() == info


def test_load_stored_returns_canvas_relevant_records():
    """load_stored parses the saved workbook into approved, Canvas-relevant records."""
    report_store.save_report("r.xlsx", _xlsx([_row("S1")]))
    parsed = report_store.load_stored()
    assert [r.student_id for r in parsed.records] == ["S1"]
    assert parsed.records[0].course_key == "THE-115-OL-C"


def test_load_stored_reuses_parse_until_file_changes():
    """A second load returns the cached parse; a new save invalidates it."""
    report_store.save_report("r.xlsx", _xlsx([_row("S1")]))
    first = report_store.load_stored()
    assert report_store.load_stored() is first

    report_store.save_report("r.xlsx", _xlsx([_row("S2")]))
    assert [r.student_id for r in report_store.load_stored().records] == ["S2"]


def test_bad_layout_is_rejected_and_keeps_previous_report():
    """A workbook with the wrong header raises and leaves the stored report untouched."""
    report_store.save_report("good.xlsx", _xlsx([_row("S1")]))
    with pytest.raises(GoldStandardFormatError):
        report_store.save_report("bad.xlsx", _xlsx([], header=["Request #", "Name"]))
    assert report_store.get_info().filename == "good.xlsx"


def test_bad_save_leaves_no_temp_files(data_dir):
    """A rejected upload's temporary file is cleaned up."""
    with pytest.raises(Exception):
        report_store.save_report("bad.xlsx", b"not a zip")
    assert list(data_dir.iterdir()) == []


def test_corrupt_sidecar_reads_as_no_report(data_dir):
    """A sidecar that isn't valid JSON for ReportInfo makes get_info return None rather than crash."""
    report_store.save_report("r.xlsx", _xlsx([_row()]))
    (data_dir / report_store.META_FILENAME).write_text("{not json", encoding="utf-8")
    assert report_store.get_info() is None


def test_delete_removes_files_and_reports_whether_anything_was_there():
    """delete_report returns True when it removed something and False when nothing was stored."""
    report_store.save_report("r.xlsx", _xlsx([_row()]))
    assert report_store.delete_report() is True
    assert report_store.get_info() is None
    assert report_store.load_stored() is None
    assert report_store.delete_report() is False
