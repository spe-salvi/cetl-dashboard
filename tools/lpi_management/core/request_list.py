"""
core/request_list.py

Builds the rows that will eventually populate the 'Request List' sheet of
OnlineEvaluationUpload. For each section, this figures out:
  - the Section value, MODALITY, and (via those) the AR/special-
    arrangement flag -- all derived from SIS_ID rather than the raw
    Section column (see core/modality.py's section_suffix_from_sis_id
    for why: it sidesteps a real bug where a night class's "NA" Section
    value gets silently read as blank).
  - the evaluation form, but ONLY for online sections so far:
        L15 if the course is in the Natural Science Core list
        L9  for every other online course
    On-Ground and Hybrid sections are left with no form for now -- that
    logic (matching against the professor's evaluation history) lives in
    core/form_matching.py.
  - carries FIRST_BEGIN_DTE/LAST_END_DTE through unchanged, for
    core/dates.py to turn into OpenDate/CloseDate/ReportsAvailable
    later in the pipeline (core/request_assembly.py).

Ported from the reference's app/core/request_list.py. The only real
change: ``build_request_rows`` now takes an already-loaded
SectionMasterResult and nat_sci_core_codes set (built by pipeline.py
from the uploaded files) instead of paths -- see ingestion/
section_master.py and load_nat_sci_core_codes() below for the upload
adaptation.

WHERE SIS_ID COMES FROM
--------------------------
The current export already includes a pre-built SIS_ID column, generated
upstream. We use that directly rather than reconstructing it ourselves
with create_section_sis_id() (the boss's function, kept below for
reference/tests) -- the source is more likely to stay correct than us
rebuilding it from parts, especially while the upstream SQL is still
being actively fixed (see ingestion/section_master.py).
"""
import logging
from dataclasses import dataclass

import pandas as pd

from tools.lpi_management.core.modality import modality_from_section, section_suffix_from_sis_id
from tools.lpi_management.ingestion.section_master import SectionMasterResult

logger = logging.getLogger(__name__)


@dataclass
class RequestListResult:
    """build_request_rows' output: the normal per-section rows plus the multi-instructor rows carried along untouched."""

    rows: pd.DataFrame
    multi_instructor_rows: pd.DataFrame


def create_section_sis_id(yr_cde: str, trm_cde: str, subterm_cde: str, crs_cde: str) -> str:
    """
    Written by [boss]. Turns a course code like 'ACC  304  HY   B' into a
    single dash-joined ID, e.g. '202610-ACC-304-HY-B', and prefixes it with
    the year/term/subterm. Not currently used in the main pipeline (see
    module docstring) -- kept for reference and in case we ever need to
    build a SIS_ID ourselves again.
    """
    crs_cde = " ".join(crs_cde.split()).replace(" ", "-")
    return f"{yr_cde}{trm_cde}{subterm_cde if subterm_cde else ''}-{crs_cde}"


def load_nat_sci_core_codes(file_obj) -> set:
    """
    Reads the Online Natural Science Core Excel upload and returns a set
    of course codes like {'BIO 122', 'PHY 105', ...} so we can quickly
    check membership with `code in nat_sci_core_codes`.

    `file_obj` is a file-like object (an uploaded file's bytes, wrapped
    in io.BytesIO by routes.py). This file is REQUIRED -- the reference's
    own load_nat_sci_core_codes() has no fallback for a missing file (a
    bare pd.read_excel(path) that raises FileNotFoundError), so routes.py
    requires this upload and rejects the request with a 422 if it's
    missing, matching that behavior faithfully rather than inventing a
    new "optional, degrade gracefully" semantics for it (see
    docs/HISTORY.md for the design-decision writeup).
    """
    df = pd.read_excel(file_obj)
    codes = set()
    for _, row in df.iterrows():
        if pd.isna(row["crs_comp1"]) or pd.isna(row["crs_comp2"]):
            continue
        subject = str(row["crs_comp1"]).strip()
        number = _course_number_text(row["crs_comp2"])
        codes.add(f"{subject} {number}")
    return codes


def _course_number_text(raw) -> str:
    """
    Course number as plain text, e.g. 122 -> "122".

    A single blank cell makes pandas read the whole number column as
    floats, which would otherwise turn every code into "BIO 122.0" and
    silently stop every Nat Sci Core course from matching.
    """
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return str(raw).strip()


def assign_online_form(abbrev: str, number: str, nat_sci_core_codes: set) -> str:
    """L15 if the course is in the Nat Sci Core list, otherwise L9."""
    course_code = f"{abbrev} {number}"
    return "L15" if course_code in nat_sci_core_codes else "L9"


def build_request_rows(
    section_master_result: SectionMasterResult, nat_sci_core_codes: set
) -> RequestListResult:
    """
    Given an already-loaded SectionMasterResult (ingestion.section_master.
    load_section_master()) and the Nat Sci Core code set
    (load_nat_sci_core_codes()), builds one output row per section with
    modality and (for online sections) form.

    Returns a RequestListResult: .rows is the normal request-list rows,
    .multi_instructor_rows passes through the sections that were held
    back for manual review (see ingestion/section_master.py) -- this
    function doesn't do anything with them itself, just carries them
    along so pipeline.py can write them out separately.
    """
    sections = section_master_result.sections

    output_rows = []
    special_arrangement_courses = []

    for _, section in sections.iterrows():
        abbrev = str(section["Abbreviation"]).strip()
        number = str(section["Number"]).strip()

        raw_section = section_suffix_from_sis_id(section["SIS_ID"], abbrev, number)
        if raw_section is None:
            logger.warning(
                "Couldn't find '-%s-%s-' inside SIS_ID %r -- falling back "
                "to the raw Section column for this row",
                abbrev, number, section["SIS_ID"],
            )
            raw_section = section.get("Section")

        modality = modality_from_section(raw_section)
        # The Section output is the FULL derived suffix, unmodified --
        # "OL B" stays "OL B", not stripped down to "B". modality is
        # computed separately (above) for internal use (form assignment,
        # history matching); it doesn't change what goes in Section.

        if "AR" in str(raw_section).upper().split():
            # "AR" = taught by special arrangement. Still On-Ground (not
            # OL/HY, so modality_from_section already handles it
            # correctly) -- this is purely a heads-up for manual review,
            # since these don't necessarily follow a normal offering
            # pattern.
            special_arrangement_courses.append(f"{abbrev} {number} ({raw_section})")

        form = None
        if modality == "Online":
            form = assign_online_form(abbrev, number, nat_sci_core_codes)

        output_rows.append(
            {
                "SIS_ID": section["SIS_ID"],
                "YR_CDE": section.get("YR_CDE"),
                "TRM_CDE": section.get("TRM_CDE"),
                "SUBTERM_CDE": section.get("SUBTERM_CDE"),
                "CRS_ABBREV": abbrev,
                "CRS_NUMBER": number,
                "SECTION": raw_section,
                "MODALITY": modality,
                "LEAD_INSTRUCTR_ID": section.get("LEAD_INSTRUCTR_ID"),
                "FORM": form,
                "FIRST_BEGIN_DTE": section.get("FIRST_BEGIN_DTE"),
                "LAST_END_DTE": section.get("LAST_END_DTE"),
            }
        )

    request_list_columns = [
        "SIS_ID", "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "CRS_ABBREV", "CRS_NUMBER",
        "SECTION", "MODALITY", "LEAD_INSTRUCTR_ID", "FORM", "FIRST_BEGIN_DTE", "LAST_END_DTE",
    ]
    # Explicit columns even when output_rows is empty -- pd.DataFrame([])
    # on its own produces a DataFrame with NO columns at all (not just no
    # rows), which breaks the very next line. A term where every section
    # happens to be multi-instructor is an edge case worth handling
    # cleanly, not crashing on.
    result = pd.DataFrame(output_rows, columns=request_list_columns)
    logger.info("Built %d request-list rows", len(result))
    logger.info("Modality breakdown:\n%s", result["MODALITY"].value_counts().to_string())

    if special_arrangement_courses:
        logger.warning(
            "%d current-term section(s) marked 'AR' (special arrangement) "
            "-- worth a manual look: %s",
            len(special_arrangement_courses), special_arrangement_courses,
        )

    return RequestListResult(rows=result, multi_instructor_rows=section_master_result.multi_instructor_rows)
