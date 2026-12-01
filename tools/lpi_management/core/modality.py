"""
core/modality.py

One rule for deciding modality (Online / Hybrid / On-Ground) from a raw
Section value like "OL A", "HY B", "NA", or plain "A" -- used by BOTH
the current term's Section Master (core/request_list.py) and the
historical evaluation files (ingestion/eval_history.py).

Ported unchanged from the reference (app/core/modality.py), except that
it reads its tokens from this tool's local ``config.py`` module
constants instead of a pydantic ``settings`` object -- see config.py's
docstring for why the Canvas-credential fields were dropped but these
business-config fields were kept.
"""
from tools.lpi_management.config import GAMING_TOKENS, HYBRID_TOKENS, ONLINE_TOKENS


def modality_from_section(section) -> str:
    """
    - contains a token from ONLINE_TOKENS  -> "Online"
    - contains a token from HYBRID_TOKENS   -> "Hybrid"
    - anything else (including blank/NaN, "NA", "DS", "AR", etc.)
      -> "On-Ground"

    Tokens are uppercased before comparison -- ONLINE_TOKENS/
    HYBRID_TOKENS are defined in uppercase ("OL", "HY"), and without
    this, a lowercase "ol"/"hy" in the data (a manual data-entry typo,
    say) would silently fall through to "On-Ground" instead of being
    recognized.

    This is for FORM assignment (L9/L15 for online, history-matching for
    everything else) -- a different, unrelated classification from
    date_category_from_section() below, which is for the evaluation
    window DATES and has its own three-way split. Don't conflate them:
    a Hybrid section is "Hybrid" here, but "On-Ground" for date rules.
    """
    tokens = {token.upper() for token in str(section).split()}
    if tokens & ONLINE_TOKENS:
        return "Online"
    if tokens & HYBRID_TOKENS:
        return "Hybrid"
    return "On-Ground"


def date_category_from_section(section) -> str:
    """
    Which of the three evaluation-window date rule sets (see config.py
    and core/dates.py) applies to this section: "Online" (contains an
    online token), "Gaming" (contains a token from GAMING_TOKENS, e.g.
    "GA"), or "On-Ground" (everything else -- this bucket also includes
    Hybrid sections, since there's no separate date rule set for
    Hybrid).

    Checked in this order -- Online first, then Gaming -- since no
    section has been seen with both tokens, but if one ever shows up,
    Online wins rather than the outcome being arbitrary.
    """
    tokens = {token.upper() for token in str(section).split()}
    if tokens & ONLINE_TOKENS:
        return "Online"
    if tokens & GAMING_TOKENS:
        return "Gaming"
    return "On-Ground"


def section_suffix_from_sis_id(sis_id: str, abbrev: str, number: str) -> str:
    """
    Derives the Section value directly from the SIS_ID, rather than
    trusting the Section Master's separate "Section" column.

    A SIS_ID looks like "<term prefix>-<Abbreviation>-<Number>-<suffix>",
    e.g. "202610-THE-101-OL-A" or "202610GA-PHL-113-GA-1". Everything
    after the course code is the section, hyphen-joined in the source --
    this returns it space-joined instead: "THE-101-B" -> "B",
    "THE-101-GA-1" -> "GA 1", "THE-101-OL-A" -> "OL A".

    This sidesteps a real bug in the separate Section column: a night
    class is marked "NA" there, and pandas' Excel reader treats the
    literal text "NA" as a missing value by default, silently turning it
    into a blank cell. SIS_ID never has this problem -- "NA" only ever
    shows up as part of a longer string like "202610-BIO-237-NA", which
    pandas has no reason to treat as missing. (The Section Master is
    still read defensively with keep_default_na=False as a second line
    of defense -- see ingestion/section_master.py -- but deriving from
    SIS_ID means this function doesn't actually depend on that.)

    Returns None if the "-<Abbreviation>-<Number>-" marker isn't found
    in the SIS_ID at all (a sign something is genuinely wrong with that
    row, worth surfacing rather than guessing at).
    """
    marker = f"-{abbrev}-{number}-"
    index = str(sis_id).find(marker)
    if index == -1:
        return None
    suffix = str(sis_id)[index + len(marker):]
    return suffix.replace("-", " ")
