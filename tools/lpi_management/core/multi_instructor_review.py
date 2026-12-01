"""
core/multi_instructor_review.py

Multi-instructor sections are held back from the main Request List
entirely (see ingestion/section_master.py) because there's no
automatic rule for "which instructor's history should this section's
form be matched against" when more than one instructor teaches it.

For the manual-review file itself, though, it's useful to show what form
and evaluation-window dates EACH instructor's row would get if that
section only had them -- so the reviewer isn't starting from nothing.
This module adds that: for each (section, instructor) row, it computes
the same Form/OpenDate/CloseDate/ReportsAvailable the main pipeline would
have computed for a single-instructor section, using the exact same
rules (core/request_list.py's assign_online_form, core/
form_matching.py's assign_form_from_history, core/dates.py's
compute_dates) -- just run once per instructor row instead of once per
section.

Ported unchanged from the reference (app/core/multi_instructor_review.py).

WHICH INSTRUCTOR "COUNTS" FOR THE HISTORY MATCH
-------------------------------------------------
For an On-Ground/Hybrid section, the professor-match pass in
assign_form_from_history() needs a specific instructor. Here, each row
uses ITS OWN instructor (INSTRCTR_ID_NUM) for that pass -- so two
co-instructors on the same course can end up with different suggested
forms if their individual histories differ. This is a deliberate choice
(confirmed with the reference author), not an accident: the review file
already has one row per instructor, so matching each row against that
same instructor's own history is the most natural reading of "as if
this section had only one instructor."

WHERE Section COMES FROM
--------------------------
Like the main pipeline, Section is re-derived from SIS_ID (via
section_suffix_from_sis_id) rather than trusted from the raw Section
column, to sidestep the same "NA" night-class bug fixed elsewhere (see
core/modality.py). This OVERWRITES the raw Section value that came
through from ingestion/section_master.py.
"""
import logging

import pandas as pd

from tools.lpi_management.core.dates import compute_dates
from tools.lpi_management.core.form_matching import assign_form_from_history
from tools.lpi_management.core.modality import modality_from_section, section_suffix_from_sis_id
from tools.lpi_management.core.request_list import assign_online_form

logger = logging.getLogger(__name__)

MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS = [
    "SIS_ID", "Abbreviation", "Number", "Section",
    "INSTRCTR_ID_NUM", "LAST_NAME", "FIRST_NAME", "LOAD_PERCENTAGE",
    "LEAD_INSTRCTR_FLG", "Form", "OpenDate", "CloseDate", "ReportsAvailable",
]


def _form_for_row(row: pd.Series, modality: str, nat_sci_core_codes: set, history: pd.DataFrame) -> str:
    """Pick the suggested Form for one (section, instructor) review row, using the same rules as a single-instructor section."""
    # Normalize to stripped strings exactly like build_request_rows() does:
    # Excel hands Number over as an int, but history's CRS_NUMBER is a str,
    # so comparing the raw values never matched and every row fell to "X".
    abbrev = str(row["Abbreviation"]).strip()
    number = str(row["Number"]).strip()

    if modality == "Online":
        return assign_online_form(abbrev, number, nat_sci_core_codes)

    # On-Ground/Hybrid: reuse assign_form_from_history exactly as the main
    # pipeline does, built from THIS row's own instructor (see module
    # docstring) rather than a section-level LEAD_INSTRUCTR_ID.
    pseudo_section = pd.Series(
        {
            "LEAD_INSTRUCTR_ID": row["INSTRCTR_ID_NUM"],
            "CRS_ABBREV": abbrev,
            "CRS_NUMBER": number,
            "MODALITY": modality,
        }
    )
    return assign_form_from_history(pseudo_section, history)


def enrich_multi_instructor_review(
    multi_instructor_rows: pd.DataFrame, nat_sci_core_codes: set, history: pd.DataFrame
) -> pd.DataFrame:
    """
    Takes ingestion.section_master.load_section_master()'s
    .multi_instructor_rows (one row per section/instructor pair, held
    back from the main Request List) and adds Form/OpenDate/CloseDate/
    ReportsAvailable to each row -- what that row's instructor would get
    if this were a normal single-instructor section.

    `nat_sci_core_codes`: from core.request_list.load_nat_sci_core_codes().
    `history`: from ingestion.eval_history.load_evaluation_history().
    """
    if multi_instructor_rows.empty:
        return pd.DataFrame(columns=MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS)

    enriched = multi_instructor_rows.copy()

    derived_sections = enriched.apply(
        lambda row: section_suffix_from_sis_id(row["SIS_ID"], row["Abbreviation"], row["Number"])
        or row["Section"],
        axis=1,
    )
    enriched["Section"] = derived_sections

    modalities = enriched["Section"].apply(modality_from_section)

    enriched["Form"] = [
        _form_for_row(row, modality, nat_sci_core_codes, history)
        for (_, row), modality in zip(enriched.iterrows(), modalities)
    ]

    dates = enriched.apply(
        lambda row: compute_dates(row["FIRST_BEGIN_DTE"], row["LAST_END_DTE"], row["Section"]),
        axis=1,
    )
    enriched["OpenDate"] = dates.apply(lambda d: d[0])
    enriched["CloseDate"] = dates.apply(lambda d: d[1])
    enriched["ReportsAvailable"] = dates.apply(lambda d: d[2])

    logger.info(
        "Enriched %d multi-instructor review row(s) across %d section(s) "
        "with Form/OpenDate/CloseDate/ReportsAvailable",
        len(enriched), enriched["SIS_ID"].nunique(),
    )

    return enriched[MULTI_INSTRUCTOR_REVIEW_OUTPUT_COLUMNS]
