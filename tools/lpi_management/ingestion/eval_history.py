"""
ingestion/eval_history.py

Loads the historical "evaluation_list_<Term>.csv" uploads (one per
term, e.g. Fa25, Sp26) and turns them into a single table we can search
for "what form did this professor/course get last time".

Ported from the reference's app/ingestion/eval_history.py. The only
real change: ``load_evaluation_history`` now takes a list of file-like
objects (uploaded files' bytes, wrapped in io.BytesIO by routes.py)
instead of globbing a local input_dir -- there is no fixed filename
pattern to match in the web version, since a user can name their
uploads anything (see routes.py). An EMPTY list is valid input, same as
the reference's "glob matched nothing" case: it produces an empty
history table with a warning, not an error, and every On-Ground/Hybrid
section then falls through to config.NO_MATCH_FORM ("X") -- history
files are therefore OPTIONAL, matching the reference's own behavior
faithfully (see docs/HISTORY.md for the design-decision writeup).

MODALITY COMES FROM SECTION -- NOT FROM TERM
-----------------------------------------------
Earlier versions of this file tried to use the `Term` label (e.g.
"Fall On-Ground" vs "Fall Online Long") to decide modality. That was
wrong: Term and Section can disagree (a section can be individually
online even inside a "Fall On-Ground" term), so Term isn't trustworthy
for this. The actual rule, confirmed against the real data: look ONLY
at the `Section` value.
    - contains an "OL" token  -> Online (excluded -- handled separately
                                  by the Nat Sci Core rule, no history
                                  needed)
    - contains an "HY" token  -> Hybrid
    - anything else           -> On-Ground. This includes a few special
                                  designators that are still On-Ground:
                                    "NA" - a night-course marker
                                    "DS" - a specific designation, still
                                           On-Ground
                                    "AR" - "by special arrangement".
                                           Still counted as On-Ground.
`Term` and `Year` are still used, but only to compute recency (SORT_KEY)
for "most recent match" -- never to decide modality.

Modality parsing itself lives in core/modality.py, shared with
core/request_list.py's handling of the current term -- see that module
for why.

A CSV-READING GOTCHA THAT MATTERS HERE
----------------------------------------
pandas' read_csv treats the literal text "NA" as a missing value by
default and silently turns it into NaN. In this data, "NA" is a real,
meaningful Section value (a night-course marker), not a blank cell --
so we turn that default behavior off (keep_default_na=False) or every
night-course row would look empty and get misclassified.
"""
import logging

import pandas as pd

from tools.lpi_management.core.modality import modality_from_section

logger = logging.getLogger(__name__)

SEASON_ORDER = {"Spring": 0, "Summer": 1, "Fall": 2}

# Forms that only exist because of the Nat Sci Core online rule. If a row
# ends up with one of these despite looking On-Ground/Hybrid by its
# Section text, trust the form, not the section text -- it's a sign the
# section used some online marker we don't otherwise recognize (this
# happened with "UL" in the real data, for example).
ONLINE_ONLY_FORMS = {"L9", "L15"}

HISTORY_COLUMNS = [
    "SORT_KEY", "Year", "SEASON", "Term", "InstructorID",
    "CRS_ABBREV", "CRS_NUMBER", "Section", "MODALITY", "Form",
]


def _season_from_term_label(term_label: str) -> str:
    """Turn a Term label like "Fall On-Ground" or "SU Long" into Fall, Spring, or Summer for recency sorting."""
    if term_label.startswith("Fall"):
        return "Fall"
    if term_label.startswith("Spring"):
        return "Spring"
    return "Summer"  # everything else in this data is a "SU ..." label


def load_one_term_file(file_obj, name: str = "<upload>") -> pd.DataFrame:
    """Reads a single term CSV (file-like object) and returns only its On-Ground/Hybrid rows."""
    # keep_default_na=False: stop pandas from treating the literal text
    # "NA" (a real night-course Section value here) as a missing value.
    df = pd.read_csv(file_obj, keep_default_na=False, na_values=[])

    df["MODALITY"] = df["Section"].map(modality_from_section)
    df["SEASON"] = df["Term"].map(_season_from_term_label)
    df["SORT_KEY"] = df["Year"].astype(int) * 10 + df["SEASON"].map(SEASON_ORDER)

    result = df[df["MODALITY"] != "Online"].copy()

    mislabeled = result["Form"].isin(ONLINE_ONLY_FORMS)
    if mislabeled.any():
        logger.warning(
            "%s: %d row(s) had an online-only Form (%s) despite an "
            "On-Ground/Hybrid-looking Section -- excluded. Sections: %s",
            name, mislabeled.sum(), ONLINE_ONLY_FORMS,
            result.loc[mislabeled, "Section"].tolist(),
        )
    result = result[~mislabeled]

    result = result.rename(columns={"CourseAbbrev": "CRS_ABBREV", "CourseNumber": "CRS_NUMBER"})
    result["CRS_NUMBER"] = result["CRS_NUMBER"].astype(str)

    return result[
        [
            "SORT_KEY", "Year", "SEASON", "Term", "InstructorID",
            "CRS_ABBREV", "CRS_NUMBER", "Section", "MODALITY", "Form",
        ]
    ]


def load_evaluation_history(files: list) -> pd.DataFrame:
    """
    Loads every uploaded term CSV in `files` (a list of (name, file_obj)
    tuples) and concatenates them into one On-Ground/Hybrid history
    table, sorted most-recent-first.

    An empty list is valid -- these history files are optional. History
    is only used to fill in the FORM for On-Ground/Hybrid sections
    (core/form_matching.py); without it, every one of those sections
    simply falls through to config.NO_MATCH_FORM ("X"), same as the
    reference's own "no history files present" behavior.
    """
    if not files:
        logger.warning("No evaluation history files supplied")
        return pd.DataFrame(columns=HISTORY_COLUMNS)

    frames = [load_one_term_file(file_obj, name) for name, file_obj in files]
    history = pd.concat(frames, ignore_index=True)
    history = history.sort_values("SORT_KEY", ascending=False).reset_index(drop=True)

    logger.info(
        "Loaded %d On-Ground/Hybrid history rows from %d term file(s)",
        len(history), len(files),
    )
    return history
