"""
core/request_assembly.py

The last step: takes our internal request-list rows (SIS_ID, MODALITY,
FORM, etc.) and reshapes them into the exact column layout the
"Request List" sheet of IASystem_OnlineEvaluationUpload expects:

    CourseID, CourseAbbrev, CourseNumber, Section, CourseType,
    InstructorID, LastName, FirstName, Form, OpenDate, CloseDate,
    ReportsAvailable

Two columns need something we don't already have on the request row:
  - LastName / FirstName -- come from the Canvas instructor lookup
    (canvas_ops.py), joined in here by instructor ID.
  - CourseType -- IASystems wants a numeric code (1/2/3), not our
    plain-English "On-Ground"/"Online"/"Hybrid" string. The mapping is
    in config.py (COURSE_TYPE_CODES), taken from the "Codes" sheet of
    the actual upload template.

OpenDate/CloseDate/ReportsAvailable are computed per row from
FIRST_BEGIN_DTE/LAST_END_DTE by core/dates.py -- see that module for
the actual date rules.

CourseID is the section's SIS_ID.

Ported unchanged from the reference (app/core/request_assembly.py)
except reading COURSE_TYPE_CODES from this tool's local config.py and
normalize_sis_id from canvas_ops.py instead of app.clients.canvas.
"""
import logging

import pandas as pd

from tools.lpi_management.canvas_ops import normalize_sis_id
from tools.lpi_management.config import COURSE_TYPE_CODES
from tools.lpi_management.core.dates import compute_dates

logger = logging.getLogger(__name__)

REQUEST_LIST_COLUMNS = [
    "CourseID", "CourseAbbrev", "CourseNumber", "Section", "CourseType",
    "InstructorID", "LastName", "FirstName", "Form", "OpenDate",
    "CloseDate", "ReportsAvailable",
]


def assemble_request_list(
    request_rows: pd.DataFrame, instructor_names: pd.DataFrame
) -> pd.DataFrame:
    """
    request_rows: output of core.request_list.build_request_rows(), after
        core.form_matching.fill_on_ground_and_hybrid_forms() has filled
        in the On-Ground/Hybrid forms too.
    instructor_names: output of
        canvas_ops.fetch_instructor_names(), with columns
        sis_id, name, last_name, first_name.
    """
    result = request_rows.copy()
    result["InstructorID"] = result["LEAD_INSTRUCTR_ID"].apply(normalize_sis_id)

    names = instructor_names.rename(columns={"sis_id": "InstructorID"})
    result = result.merge(
        names[["InstructorID", "last_name", "first_name"]],
        on="InstructorID",
        how="left",
    )

    unmatched = result["last_name"].isna().sum()
    if unmatched:
        logger.warning(
            "%d section(s) have an instructor ID Canvas didn't recognize "
            "-- LastName/FirstName will be blank for those", unmatched,
        )

    result["CourseType"] = result["MODALITY"].map(COURSE_TYPE_CODES)
    unknown_modality = result["CourseType"].isna().sum()
    if unknown_modality:
        logger.warning(
            "%d section(s) have a MODALITY with no CourseType mapping in "
            "config.COURSE_TYPE_CODES", unknown_modality,
        )

    dates = result.apply(
        lambda row: compute_dates(row["FIRST_BEGIN_DTE"], row["LAST_END_DTE"], row["SECTION"]), axis=1
    )
    result["OpenDate"] = dates.apply(lambda d: d[0])
    result["CloseDate"] = dates.apply(lambda d: d[1])
    result["ReportsAvailable"] = dates.apply(lambda d: d[2])

    missing_dates = result["CloseDate"].isna().sum()
    if missing_dates:
        logger.warning(
            "%d section(s) have no usable FIRST_BEGIN_DTE/LAST_END_DTE -- "
            "OpenDate/CloseDate/ReportsAvailable left blank for those",
            missing_dates,
        )

    output = pd.DataFrame(
        {
            "CourseID": result["SIS_ID"],
            "CourseAbbrev": result["CRS_ABBREV"],
            "CourseNumber": result["CRS_NUMBER"],
            "Section": result["SECTION"],
            "CourseType": result["CourseType"],
            "InstructorID": result["InstructorID"],
            "LastName": result["last_name"],
            "FirstName": result["first_name"],
            "Form": result["FORM"],
            "OpenDate": result["OpenDate"],
            "CloseDate": result["CloseDate"],
            "ReportsAvailable": result["ReportsAvailable"],
        }
    )

    logger.info("Assembled %d rows into Request List format", len(output))
    return output[REQUEST_LIST_COLUMNS]
