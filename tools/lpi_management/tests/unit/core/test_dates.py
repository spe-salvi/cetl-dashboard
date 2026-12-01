"""Ported from the reference's tests/core/test_dates.py, unchanged (module import path only)."""
import pandas as pd

from tools.lpi_management.core.dates import compute_dates

BEGIN = "2026-08-24"
END = "2026-12-11"


def test_on_ground_is_the_default_for_a_plain_section():
    """A plain section letter uses the On-Ground close/open/reports offsets."""
    open_date, close_date, report_date = compute_dates(BEGIN, END, "A")
    assert close_date == pd.Timestamp("2026-12-04")
    assert report_date == pd.Timestamp("2026-12-21")
    assert open_date == pd.Timestamp("2026-11-22")


def test_on_ground_is_also_the_default_for_hybrid_and_no_section_at_all():
    """Hybrid and missing sections fall back to the On-Ground date rules."""
    for section in ("HY A", None):
        open_date, close_date, report_date = compute_dates(BEGIN, END, section)
        assert close_date == pd.Timestamp("2026-12-04")
        assert report_date == pd.Timestamp("2026-12-21")
        assert open_date == pd.Timestamp("2026-11-22")


def test_gaming_section_uses_the_gaming_rules():
    """A GA section uses the Gaming offsets, including the flat 7-day open window."""
    open_date, close_date, report_date = compute_dates(BEGIN, END, "GA 1")
    assert close_date == pd.Timestamp("2026-12-06")
    assert report_date == pd.Timestamp("2026-12-25")
    assert open_date == pd.Timestamp("2026-11-29")


def test_online_section_uses_the_online_rules():
    """An OL section uses the Online offsets."""
    open_date, close_date, report_date = compute_dates(BEGIN, END, "OL A")
    assert close_date == pd.Timestamp("2026-12-09")
    assert report_date == pd.Timestamp("2026-12-21")
    assert open_date == pd.Timestamp("2026-11-27")


def test_open_date_scales_with_shorter_course_length():
    """A shorter course gets a proportionally shorter open window."""
    open_date, close_date, _ = compute_dates("2026-08-24", "2026-10-16", "A")
    assert close_date == pd.Timestamp("2026-10-09")
    assert (close_date - open_date).days == 6


def test_missing_dates_return_all_none_not_crashed():
    """A missing begin or end date gives three Nones instead of an error."""
    open_date, close_date, report_date = compute_dates(None, END, "A")
    assert (open_date, close_date, report_date) == (None, None, None)

    open_date, close_date, report_date = compute_dates(BEGIN, pd.NaT, "A")
    assert (open_date, close_date, report_date) == (None, None, None)


def test_end_before_begin_returns_all_none_not_crashed(caplog):
    """An end date before the begin date gives three Nones and logs a warning."""
    with caplog.at_level("WARNING"):
        result = compute_dates(END, BEGIN, "A")

    assert result == (None, None, None)
    assert any("before FIRST_BEGIN_DTE" in message for message in caplog.messages)
