"""
ingestion/section_master.py

Loads the raw Section Master Excel upload and splits it into two things:
  - sections: one row per real, single-instructor section -- what the
    rest of the pipeline (form assignment, dates, Canvas lookup) works
    with.
  - multi_instructor_rows: every row for a section that has more than
    one DISTINCT instructor (genuinely co-taught, not just a repeated
    row for the same person) -- excluded from the main pipeline
    entirely and handed back separately for manual review, since there's
    no automatic rule for "which instructor's history should this
    section's form be matched against" when there's more than one.

Ported from the reference's app/ingestion/section_master.py. The only
real change: ``load_section_master`` now takes a file-like object (an
uploaded file's bytes, wrapped in io.BytesIO by routes.py) instead of a
path on the local filesystem -- there is no ``input/`` folder in the
web version, every input is a multipart upload (see routes.py).

WHAT THIS FILE HANDLES: DUPLICATE ROWS AND MULTI-INSTRUCTOR SECTIONS
--------------------------------------------------------------------------
The export can contain multiple rows for the same section (same
SIS_ID) -- this comes from an upstream SQL join (in the source system,
not here) that fans a single section out once per co-instructor on the
course. Checked against the real data: every duplicated SIS_ID turned
out to be a genuinely co-taught section (2 to 7 real, distinct
instructors), not an artifact of the same person's row being repeated
for no reason -- but this file still defends against that possibility
too (see _split_out_multi_instructor_sections), in case a future export
ever produces pure repeat-rows for a single-instructor section.

WHAT THIS FILE ALSO HANDLES: CROSS-LISTED CHILD SECTIONS
------------------------------------------------------------
A cross-listed course has one "parent" section and one or more "child"
sections cross-listed into it -- e.g. a single class taught once but
also offered under a second department's course number. Each child row
has SIS_ID_parent set to the parent's SIS_ID; every parent (and every
ordinary, non-cross-listed section) has SIS_ID_parent blank.

Per policy, a child always gets the exact same evaluation form as its
parent -- so showing it separately in the Request List would just be a
redundant duplicate. Only the parent needs to appear in the output, so
child rows are dropped entirely here, before anything downstream ever
sees them.

WHY THIS FILE READS EXCEL WITH keep_default_na=False
--------------------------------------------------------
Some sections are night classes, marked "NA" in the Section column.
pandas treats the literal text "NA" as a missing value by default --
even when reading Excel, not just CSV -- so without this, every night
class's Section would silently read as a blank cell instead of "NA".
(core/request_list.py actually derives Section from SIS_ID now, which
sidesteps this bug entirely on its own -- see core/modality.py's
section_suffix_from_sis_id -- but reading the raw file defensively here
is a second line of defense for anything else that might read the
Section column directly.)
"""
import logging
from dataclasses import dataclass

import pandas as pd

logger = logging.getLogger(__name__)

# Columns kept in the multi-instructor review output -- just what a
# human needs to see to review the section and its instructors, not
# every column from the raw export. FIRST_BEGIN_DTE/LAST_END_DTE aren't
# shown directly in the final review file -- they're carried through so
# core/multi_instructor_review.py can compute each row's
# OpenDate/CloseDate/ReportsAvailable the same way the main Request List
# does.
MULTI_INSTRUCTOR_REVIEW_COLUMNS = [
    "SIS_ID", "Abbreviation", "Number", "Section",
    "INSTRCTR_ID_NUM", "LAST_NAME", "FIRST_NAME", "LOAD_PERCENTAGE",
    "LEAD_INSTRCTR_FLG", "FIRST_BEGIN_DTE", "LAST_END_DTE",
]


@dataclass
class SectionMasterResult:
    """load_section_master's output: clean single-instructor sections, and the co-taught rows held back for review."""

    sections: pd.DataFrame
    multi_instructor_rows: pd.DataFrame


def _split_out_multi_instructor_sections(df: pd.DataFrame) -> tuple:
    """
    Returns (remaining_df, multi_instructor_review_df).

    A section is "multi-instructor" if it has more than one DISTINCT
    INSTRCTR_ID_NUM among its rows -- not just more than one row, since
    a single instructor's row can itself be repeated (see module
    docstring).
    """
    if "INSTRCTR_ID_NUM" not in df.columns:
        # Older exports (or a minimal test fixture) might not have this
        # column at all -- nothing to split out, not an error.
        return df, pd.DataFrame(columns=MULTI_INSTRUCTOR_REVIEW_COLUMNS)

    distinct_instructor_counts = df.groupby("SIS_ID")["INSTRCTR_ID_NUM"].transform("nunique")
    is_multi_instructor = distinct_instructor_counts > 1

    # FIRST_BEGIN_DTE/LAST_END_DTE might not be in an older export or a
    # minimal test fixture -- default to blank (NaT) rather than KeyError,
    # same defensive stance as the column-presence checks elsewhere in
    # this file. Without real dates, downstream date calculation for
    # these rows just comes out blank too (see core/dates.py).
    df = df.copy()
    for date_column in ("FIRST_BEGIN_DTE", "LAST_END_DTE"):
        if date_column not in df.columns:
            df[date_column] = pd.NaT

    multi_instructor_rows = df.loc[is_multi_instructor, MULTI_INSTRUCTOR_REVIEW_COLUMNS]
    # One row per (section, instructor) -- not one per raw duplicate row.
    multi_instructor_rows = multi_instructor_rows.drop_duplicates(
        subset=["SIS_ID", "INSTRCTR_ID_NUM"]
    ).sort_values(["SIS_ID", "LEAD_INSTRCTR_FLG"], ascending=[True, False]).reset_index(drop=True)

    if is_multi_instructor.any():
        logger.warning(
            "%d section(s) have more than one instructor -- pulled out "
            "for manual review instead of the main Request List: %s",
            df.loc[is_multi_instructor, "SIS_ID"].nunique(),
            sorted(df.loc[is_multi_instructor, "SIS_ID"].unique().tolist()),
        )

    remaining = df.loc[~is_multi_instructor].reset_index(drop=True)
    return remaining, multi_instructor_rows


def _drop_cross_listed_children(df: pd.DataFrame) -> pd.DataFrame:
    """Remove cross-listed child sections (non-blank SIS_ID_parent) so only the parent appears in the Request List."""
    if "SIS_ID_parent" not in df.columns:
        # Older exports (or a minimal test fixture) might not have this
        # column at all -- nothing to drop, not an error.
        return df

    # A blank SIS_ID_parent can show up as either NaN or an empty string
    # here -- empty string because this file is read with
    # keep_default_na=False (see load_section_master), which stops
    # pandas from guessing at missing values but also means a genuinely
    # blank cell comes through as "" instead of NaN. Check for both.
    sis_id_parent = df["SIS_ID_parent"].astype(str).str.strip()
    is_child = df["SIS_ID_parent"].notna() & (sis_id_parent != "") & (sis_id_parent.str.lower() != "nan")

    # The source data also marks this with X_LISTED_SECTION ("P" for
    # parent, "C" for child) -- if that ever disagrees with
    # SIS_ID_parent, that's a data problem worth surfacing rather than
    # silently trusting one field over the other.
    if "X_LISTED_SECTION" in df.columns:
        disagreement = is_child != (df["X_LISTED_SECTION"] == "C")
        if disagreement.any():
            logger.warning(
                "%d row(s) disagree between SIS_ID_parent and "
                "X_LISTED_SECTION on whether they're a cross-listed "
                "child -- worth checking manually: %s",
                disagreement.sum(), df.loc[disagreement, "SIS_ID"].tolist(),
            )

    if is_child.any():
        logger.info(
            "%d cross-listed child section(s) dropped (they inherit the "
            "same form as their parent, so only the parent needs to "
            "appear in the Request List): %s",
            is_child.sum(), df.loc[is_child, "SIS_ID"].tolist(),
        )

    return df[~is_child].reset_index(drop=True)


def load_section_master(file_obj, sheet_name: str = "Sheet1") -> SectionMasterResult:
    """
    Reads the raw Section Master upload (a file-like object -- e.g.
    io.BytesIO around an UploadFile's bytes) and returns a
    SectionMasterResult:
      - .sections: one row per real, single-instructor section --
        deduplicated on SIS_ID, cross-listed children dropped, and
        multi-instructor sections excluded (see module docstring for all
        three).
      - .multi_instructor_rows: every (section, instructor) pair for the
        excluded multi-instructor sections, for manual review.

    Reads ``sheet_name`` ("Sheet1") when the workbook has it, otherwise its
    first sheet, so a renamed sheet still works. Raises ValueError when that
    sheet has no SIS_ID column (almost always the wrong file).
    """
    workbook = pd.ExcelFile(file_obj)
    sheets = workbook.sheet_names
    sheet = sheet_name if sheet_name in sheets else sheets[0]
    if sheet != sheet_name:
        logger.info("Section Master has no %r sheet; reading %r instead", sheet_name, sheet)
    # keep_default_na=False: stop pandas from treating the literal text
    # "NA" (a real night-class Section value here) as a missing value.
    df = workbook.parse(sheet, keep_default_na=False, na_values=[])
    if "SIS_ID" not in df.columns:
        raise ValueError(
            f"sheet {sheet!r} has no SIS_ID column. Is this the Section Master export?"
        )

    single_instructor_rows, multi_instructor_rows = _split_out_multi_instructor_sections(df)

    duplicate_count = single_instructor_rows["SIS_ID"].duplicated().sum()
    if duplicate_count:
        logger.warning(
            "%d duplicate row(s) found for %d section(s) -- keeping one "
            "row per SIS_ID. (Known upstream SQL join issue, expected to "
            "be fixed at the source eventually.)",
            duplicate_count,
            single_instructor_rows.loc[single_instructor_rows["SIS_ID"].duplicated(), "SIS_ID"].nunique(),
        )
    deduplicated = single_instructor_rows.drop_duplicates(subset="SIS_ID", keep="first").reset_index(drop=True)

    sections = _drop_cross_listed_children(deduplicated)

    logger.info(
        "Section Master loaded: %d raw rows -> %d section(s) (%d section(s) "
        "held back for multi-instructor review)",
        len(df), len(sections), multi_instructor_rows["SIS_ID"].nunique(),
    )
    return SectionMasterResult(sections=sections, multi_instructor_rows=multi_instructor_rows)
