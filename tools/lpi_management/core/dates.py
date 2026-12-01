"""
core/dates.py

Computes the three evaluation-window dates for a section, from its
FIRST_BEGIN_DTE and LAST_END_DTE (the course's actual start and end
dates) and its Section value (which determines the rule set -- see
core/modality.py's date_category_from_section).

Ported unchanged from the reference (app/core/dates.py) except reading
offsets from this tool's local config.py instead of pydantic settings.

THREE RULE SETS
------------------
                    On-Ground (default)   Gaming ("GA")      Online ("OL")
CloseDate           end - 7 days          end - 5 days       end - 2 days
ReportsAvailable    end + 10 days         end + 14 days      end + 10 days
OpenDate            close - 11% of        close - 7 days     close - 11% of
                    course length,        (flat, no          course length,
                    days rounded up       percentage)        days rounded up

"end" above always means LAST_END_DTE itself -- CloseDate and
ReportsAvailable are both computed directly from the course's real end
date, not chained off each other. OpenDate is the one date computed from
CloseDate rather than end date directly.

TWO ASSUMPTIONS WORTH FLAGGING
----------------------------------
1. "11% of course length" still means 11% of the FULL course
   (LAST_END_DTE minus FIRST_BEGIN_DTE), same reference as before this
   rule changed -- just measured backward from the new CloseDate instead
   of straight from LAST_END_DTE. Not the (shorter) span from CloseDate
   back to FIRST_BEGIN_DTE.
2. Gaming and Online are both detected from the Section value containing
   a "GA" or "OL" token respectively (see date_category_from_section) --
   the same field the rest of the pipeline already derives from SIS_ID,
   not a separate signal.
Both are reasonable defaults, not certainties -- flag if either is wrong.

ROUNDING: "ROUND UP" NOW, NOT "ROUND DOWN"
----------------------------------------------
The number of days is rounded UP (e.g. 11% of a 109-day course is 11.99
days -> 12, not 11). In practice, flooring the exact calculated moment
to midnight of its own day is mathematically identical to rounding the
day-count up first and then subtracting a whole number of days, as long
as CloseDate itself is a plain midnight timestamp (which it always is
here) -- so this is implemented as a floor of the exact result.
"""
import logging

import pandas as pd

from tools.lpi_management.config import (
    GAMING_CLOSE_OFFSET_DAYS,
    GAMING_OPEN_OFFSET_DAYS,
    GAMING_REPORTS_OFFSET_DAYS,
    ON_GROUND_CLOSE_OFFSET_DAYS,
    ON_GROUND_OPEN_PERCENT_BEFORE_CLOSE,
    ON_GROUND_REPORTS_OFFSET_DAYS,
    ONLINE_CLOSE_OFFSET_DAYS,
    ONLINE_OPEN_PERCENT_BEFORE_CLOSE,
    ONLINE_REPORTS_OFFSET_DAYS,
)
from tools.lpi_management.core.modality import date_category_from_section

logger = logging.getLogger(__name__)


def _rules_for_category(category: str) -> dict:
    """Look up the close/reports/open offsets from config.py for one date category (Gaming, Online, or On-Ground)."""
    if category == "Gaming":
        return {
            "close_offset_days": GAMING_CLOSE_OFFSET_DAYS,
            "reports_offset_days": GAMING_REPORTS_OFFSET_DAYS,
            "open_percent_before_close": None,
            "open_flat_days_before_close": GAMING_OPEN_OFFSET_DAYS,
        }
    if category == "Online":
        return {
            "close_offset_days": ONLINE_CLOSE_OFFSET_DAYS,
            "reports_offset_days": ONLINE_REPORTS_OFFSET_DAYS,
            "open_percent_before_close": ONLINE_OPEN_PERCENT_BEFORE_CLOSE,
            "open_flat_days_before_close": None,
        }
    return {
        "close_offset_days": ON_GROUND_CLOSE_OFFSET_DAYS,
        "reports_offset_days": ON_GROUND_REPORTS_OFFSET_DAYS,
        "open_percent_before_close": ON_GROUND_OPEN_PERCENT_BEFORE_CLOSE,
        "open_flat_days_before_close": None,
    }


def compute_dates(begin_date, end_date, section=None) -> tuple:
    """
    Returns (open_date, close_date, report_available_date) as
    pd.Timestamps, or (None, None, None) if either input date is
    missing -- a section with no real begin/end dates has nothing to
    calculate from, and shouldn't crash the whole run.

    `section` is the section's derived Section value (e.g. "OL A",
    "GA 1", "B") -- used to pick which of the three rule sets applies.
    Omitting it (or passing something with no "GA"/"OL" token) defaults
    to the On-Ground rules.
    """
    if pd.isna(begin_date) or pd.isna(end_date):
        return None, None, None

    begin_date = pd.Timestamp(begin_date).normalize()
    end_date = pd.Timestamp(end_date).normalize()

    if end_date < begin_date:
        logger.warning(
            "LAST_END_DTE (%s) is before FIRST_BEGIN_DTE (%s) -- can't "
            "compute dates for this section", end_date.date(), begin_date.date(),
        )
        return None, None, None

    category = date_category_from_section(section)
    rules = _rules_for_category(category)

    close_date = end_date - pd.Timedelta(days=rules["close_offset_days"])
    report_available_date = end_date + pd.Timedelta(days=rules["reports_offset_days"])

    if rules["open_percent_before_close"] is not None:
        duration_days = (end_date - begin_date).total_seconds() / 86400
        offset = pd.Timedelta(days=duration_days * rules["open_percent_before_close"])
        # floor() here is what makes "round the day-count up" true -- see
        # module docstring for why these are the same calculation.
        open_date = (close_date - offset).floor("D")
    else:
        open_date = close_date - pd.Timedelta(days=rules["open_flat_days_before_close"])

    return open_date, close_date, report_available_date
