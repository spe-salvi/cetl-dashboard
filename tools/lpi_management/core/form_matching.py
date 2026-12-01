"""
core/form_matching.py

Fills in the FORM for On-Ground and Hybrid sections, using the rules:

  Pass 1: same professor + same course + same modality
          -> use the form from their MOST RECENT matching offering

  Pass 2 (only if Pass 1 found nothing): same course + same modality,
          any professor -> use the form from the most recent term that
          has a match, and if that term has more than one matching
          section, prefer the earliest one alphabetically (usually "A")

  Otherwise: assign config.NO_MATCH_FORM (currently "X")

Both passes search the same history table (see ingestion/eval_history.py).
Each pass explicitly picks the highest SORT_KEY among its matches rather
than assuming the table arrives pre-sorted -- that assumption was a real
bug caught by the reference's tests (ported into
tests/unit/core/test_form_matching.py).

Ported unchanged from the reference (app/core/form_matching.py) except
reading NO_MATCH_FORM from this tool's local config.py.
"""
import logging

import pandas as pd

from tools.lpi_management.config import NO_MATCH_FORM

logger = logging.getLogger(__name__)


def _normalize_instructor_id(raw_id) -> str:
    """LEAD_INSTRUCTR_ID comes in as a float (300001.0); history's
    InstructorID comes in as a plain int. Compare them as strings."""
    if pd.isna(raw_id):
        return ""
    return str(int(float(raw_id)))


def _match_same_professor(section: pd.Series, history: pd.DataFrame) -> str | None:
    """Pass 1: the Form from this instructor's most recent offering of the same course and modality, or None."""
    instructor_id = _normalize_instructor_id(section["LEAD_INSTRUCTR_ID"])
    if not instructor_id:
        return None

    candidates = history[
        (history["InstructorID"].astype(str) == instructor_id)
        & (history["CRS_ABBREV"] == section["CRS_ABBREV"])
        & (history["CRS_NUMBER"] == section["CRS_NUMBER"])
        & (history["MODALITY"] == section["MODALITY"])
    ]
    if candidates.empty:
        return None
    # Explicitly pick the most recent match by SORT_KEY -- don't assume
    # the caller already sorted `history` for us.
    most_recent = candidates.loc[candidates["SORT_KEY"].idxmax()]
    return most_recent["Form"]


def _match_same_course(section: pd.Series, history: pd.DataFrame) -> str | None:
    """Pass 2: the Form from the most recent term anyone taught this course and modality (earliest section wins ties), or None."""
    candidates = history[
        (history["CRS_ABBREV"] == section["CRS_ABBREV"])
        & (history["CRS_NUMBER"] == section["CRS_NUMBER"])
        & (history["MODALITY"] == section["MODALITY"])
    ]
    if candidates.empty:
        return None

    most_recent_term = candidates["SORT_KEY"].max()
    same_term = candidates[candidates["SORT_KEY"] == most_recent_term]
    # Prefer the earliest section alphabetically (usually "A") when the
    # most recent matching term has more than one matching section.
    earliest_section_row = same_term.sort_values("Section").iloc[0]
    return earliest_section_row["Form"]


def assign_form_from_history(section: pd.Series, history: pd.DataFrame) -> str:
    """
    Runs both passes for one section and returns the form to assign.
    `history` should already be filtered/prepared by
    ingestion.eval_history.load_evaluation_history().
    """
    form = _match_same_professor(section, history)
    if form is not None:
        return form

    form = _match_same_course(section, history)
    if form is not None:
        return form

    return NO_MATCH_FORM


def fill_on_ground_and_hybrid_forms(
    request_rows: pd.DataFrame, history: pd.DataFrame
) -> pd.DataFrame:
    """
    Takes the request-list DataFrame from build_request_rows() (where
    On-Ground/Hybrid sections currently have FORM = None) and fills in
    every one of those using the history-matching rules. Online sections
    are left untouched -- they already have their form.
    """
    result = request_rows.copy()
    needs_form = result["MODALITY"].isin(["On-Ground", "Hybrid"])

    filled = result.loc[needs_form].apply(
        lambda section: assign_form_from_history(section, history), axis=1
    )
    result.loc[needs_form, "FORM"] = filled

    logger.info(
        "Assigned forms to %d On-Ground/Hybrid section(s) (%d fell through to '%s')",
        needs_form.sum(),
        (filled == NO_MATCH_FORM).sum(),
        NO_MATCH_FORM,
    )
    return result
