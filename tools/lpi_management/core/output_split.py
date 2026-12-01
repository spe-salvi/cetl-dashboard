"""
core/output_split.py

Splits the finished Request List (core.request_assembly.assemble_request_list's
output) into three separate tables by location, and formats it for CSV
output the way IASystems expects.

Ported unchanged from the reference (app/core/output_split.py) except
reading CSV_DATE_FORMAT from this tool's local config.py.

WHY A SPLIT
-----------
The single Request List needs to become three separate uploads: Gaming
(Austria), Online, and On-Ground. This reuses the exact same
Gaming/Online/On-Ground classification already built for the evaluation-
window date rules (core/modality.py's date_category_from_section,
applied to the row's Section value) rather than introducing a second,
separate classification -- verified to agree 100% with the raw Section
Master's own Location column (GA/OL/OG) on real data, so either would have
worked, but reusing the already-tested logic keeps one source of truth.

WHY DATES ARE REFORMATTED
--------------------------
OpenDate/CloseDate/ReportsAvailable come out of assemble_request_list() as
pandas Timestamps. That's fine for the .xlsx path (openpyxl writes a real
Excel date), but a bare Timestamp written to CSV renders as
"2026-12-09 00:00:00" -- not what IASystems wants. The "Data Definitions"
sheet of IASystem_OnlineEvaluationUpload.xls specifies dates as text in
MM/DD/YY (e.g. "12/09/26"), so this module reformats those three columns
to that exact string format right before the CSV split, leaving blank
("") wherever a date is missing (NaT) rather than crashing or writing
"NaT".
"""
import logging

import pandas as pd

from tools.lpi_management.config import CSV_DATE_FORMAT
from tools.lpi_management.core.modality import date_category_from_section
from tools.lpi_management.core.request_assembly import REQUEST_LIST_COLUMNS

logger = logging.getLogger(__name__)

DATE_COLUMNS = ["OpenDate", "CloseDate", "ReportsAvailable"]

# Maps date_category_from_section()'s three return values to a
# human-readable label for logging only -- the actual split keys below use
# the category strings directly, since they already match how the rest of
# the pipeline (and config.py) refers to these three buckets.
_CATEGORY_LOCATION_LABEL = {
    "Gaming": "Gaming (Austria)",
    "Online": "Online",
    "On-Ground": "On-Ground",
}


def format_dates_for_csv(request_list: pd.DataFrame) -> pd.DataFrame:
    """
    Returns a copy of request_list with OpenDate/CloseDate/ReportsAvailable
    rewritten as MM/DD/YY strings (blank for missing dates), ready to write
    straight to CSV.
    """
    formatted = request_list.copy()
    for column in DATE_COLUMNS:
        formatted[column] = formatted[column].apply(
            lambda value: value.strftime(CSV_DATE_FORMAT) if pd.notna(value) else ""
        )
    return formatted


def split_request_list_by_location(request_list: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """
    Splits the assembled Request List into three DataFrames keyed by
    "Gaming", "Online", "On-Ground" -- classified from each row's Section
    value via date_category_from_section(). Each DataFrame keeps the full
    REQUEST_LIST_COLUMNS layout and its dates already formatted as
    MM/DD/YY strings (see format_dates_for_csv above), so the result is
    ready to write straight to CSV.
    """
    formatted = format_dates_for_csv(request_list)
    category = formatted["Section"].apply(date_category_from_section)

    split = {}
    for key in ("Gaming", "Online", "On-Ground"):
        subset = formatted[category == key].reset_index(drop=True)
        split[key] = subset[REQUEST_LIST_COLUMNS]
        logger.info(
            "%s: %d section(s)", _CATEGORY_LOCATION_LABEL[key], len(subset),
        )

    total_split = sum(len(df) for df in split.values())
    if total_split != len(request_list):
        logger.warning(
            "Split rows (%d) don't add up to the input Request List (%d) "
            "-- some section's Section value didn't classify as expected",
            total_split, len(request_list),
        )

    return split
