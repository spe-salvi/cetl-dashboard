"""
config.py

Tool-local business configuration for lpi_management, ported from the
reference's config/settings.py. Everything Canvas-credential-shaped
(canvas_base_url/canvas_api_token/canvas_max_concurrency/canvas_timeout_seconds)
was DROPPED from this file on purpose — those now come from the shared,
process-wide ``elearning_shared.config.settings`` via ``get_canvas`` DI,
same as every other Canvas-touching tool in this migration (see
routes.py). Everything below is genuine business configuration (file/
column names, date-offset constants, modality tokens, form-matching
defaults) with no Canvas-credential character at all, following the
tool-local settings pattern established by portfolio_copy/config.py and
download_course_content/config.py.

There are no file-path settings here (the reference's input_dir/
output_dir/section_master_filename/etc.) — those only made sense for a
CLI tool reading fixed local files. The web version takes all inputs as
uploads instead (see routes.py/schemas.py), so those fields have no
equivalent here.
"""

from __future__ import annotations

# --- Output file names --------------------------------------------------
# The final Request List is split into three CSVs by location, using the
# same Gaming/Online/On-Ground classification already computed for the
# evaluation-window date rules (see core/modality.py's
# date_category_from_section) -- confirmed against real data to agree
# 100% with the raw Section Master's own Location column (GA/OL/OG).
REQUEST_LIST_GAMING_FILENAME = "request_list_gaming.csv"
REQUEST_LIST_ONLINE_FILENAME = "request_list_online.csv"
REQUEST_LIST_ON_GROUND_FILENAME = "request_list_on_ground.csv"
MULTI_INSTRUCTOR_REVIEW_FILENAME = "multi_instructor_review.xlsx"

# IASystems expects dates as text in MM/DD/YY (see the "Data
# Definitions" sheet of IASystem_OnlineEvaluationUpload.xls --
# OpenDate/CloseDate/ReportsAvailable are all "date (MM/DD/YY)", max
# length 8).
CSV_DATE_FORMAT = "%m/%d/%y"

# --- Modality tokens ------------------------------------------------------
# The short codes that show up inside a course code (e.g.
# "ACC  304  HY   B" or Section values like "OL A") to signal how a
# section is taught. Sets, not single strings, because the historical
# data turned out to use more than one spelling for "this is online"
# (we found "UL" in addition to "OL" -- see ingestion/eval_history.py).
ONLINE_TOKENS = {"OL"}
HYBRID_TOKENS = {"HY"}

# --- Form matching ---------------------------------------------------------
# What to assign when neither history-matching pass (same professor,
# then same course) finds anything.
NO_MATCH_FORM = "X"

# --- Output format: IASystem_OnlineEvaluationUpload "Request List" -----
# CourseType is a numeric code Canvas/IASystems expects instead of our
# plain-English MODALITY string. See the "Codes" sheet of that
# spreadsheet for the authoritative list.
COURSE_TYPE_CODES = {
    "On-Ground": 1,
    "Online": 2,
    "Hybrid": 3,
}

# --- Evaluation window dates ----------------------------------------------
# Three different rule sets depending on the section type (see
# core/dates.py and core/modality.py's date_category_from_section):
# On-Ground (the default, everything that isn't Gaming or Online),
# Gaming (SIS_ID/Section contains "GA"), and Online (contains "OL").
#
# "close_offset_days": CloseDate = LAST_END_DTE minus this many days.
# "reports_offset_days": ReportsAvailable = LAST_END_DTE plus this many
#   days (anchored to the course's actual end date, NOT to the computed
#   CloseDate).
# "open_percent_before_close": OpenDate = CloseDate minus this fraction
#   of the course's total length (LAST_END_DTE minus FIRST_BEGIN_DTE),
#   rounding the number of days in that fraction UP (e.g. 11.2% -> 12
#   days, not 11) -- Gaming instead uses a flat number of days with no
#   percentage at all.
ON_GROUND_CLOSE_OFFSET_DAYS = 7
ON_GROUND_REPORTS_OFFSET_DAYS = 10
ON_GROUND_OPEN_PERCENT_BEFORE_CLOSE = 0.11

GAMING_TOKENS = {"GA"}
GAMING_CLOSE_OFFSET_DAYS = 5
GAMING_REPORTS_OFFSET_DAYS = 14
GAMING_OPEN_OFFSET_DAYS = 7  # flat days before CloseDate, not a percentage

ONLINE_CLOSE_OFFSET_DAYS = 2
ONLINE_REPORTS_OFFSET_DAYS = 10
ONLINE_OPEN_PERCENT_BEFORE_CLOSE = 0.11
