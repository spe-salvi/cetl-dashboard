"""
tools/delete_inactive/term_config.py

Defines every logical "term" this tool can run a cleanup against. Ported
unchanged (data and validation logic) from the reference's
``config/term_config.py``.

REVIEW THIS FILE AT THE START OF EACH ACADEMIC YEAR:
    1. Update LAST_REVIEWED below.
    2. Update SUMMER / FALL / SPRING Canvas term IDs.
    3. Add/remove entries if sub-session types change.

To find Canvas term IDs: Canvas Admin > Settings > Terms, or
GET /api/v1/accounts/{account_id}/terms.

Known documentation/code mismatch (flagged, not fixed)
--------------------------------------------------------
The reference tool's own README documents a 15-row term-key table, but
this dict — TERM_DEFINITIONS, copied verbatim from the reference's own
source of truth — has only 12 keys. Three README-documented keys
(``summer-ug-online-1``, ``summer-ug-online-2``, ``summer-grad-online-2``)
do not exist here at all, and a fourth README name
(``summer-on-ground-1``) is actually named ``summer-on-ground`` in code.
Since this can't be resolved without institutional knowledge of what the
real summer sub-term lineup should be, the code (not the README) was
treated as the source of truth and ported as-is. See docs/HISTORY.md.

Prefix / sub-term reference (Summer 2026), for context on the filters
below
-----------------------------------------------------------------------
Prefix   Description                    Sub-term entry
(none)   No-prefix, not -OL-2           summer-on-ground (May 12)
(none)   No-prefix, -OL-2 suffix        summer-online-session-2 (Jun 29)
UL/G1/GC/GN/GA/MI/O1/OU/U1              summer-on-ground (May 12)
GT (non-T1/T2 subsession)               summer-grad-online-1 (May 4)
GT + -T1-                               summer-gt-1 (Jun 1)
GT + -T2-                               summer-gt-2 (Jun 22)
GM/B1/C1/J1/P1                          summer-grad-online-1 (May 4)
T1                                      summer-gt-1 (Jun 1)
T2                                      summer-gt-2 (Jun 22)
U2                                      summer-on-ground-2 (Jun 8)
O2/B2/C2/J2 + no-prefix -OL-2           summer-online-session-2 (Jun 29)

GT subsession detection: ``_is_gt_subsession()`` in service.py matches
GT-prefix courses whose SIS ID also contains -T1- or -T2-, routing them
to summer-gt-1/2 rather than summer-grad-online-1.

Fall / Spring:
    (most courses)      fall-main / spring-main (excludes GA and -OL-2)
    GA                   fall-gaming / spring-gaming
    B2 + no-prefix -OL-2 fall-ol2 / spring-ol2
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

# ---------------------------------------------------------------------------
# Last reviewed
# ---------------------------------------------------------------------------
LAST_REVIEWED = date(2026, 4, 16)
REVIEW_WARN_AFTER_DAYS = 364

# ---------------------------------------------------------------------------
# Canvas term IDs
# ---------------------------------------------------------------------------
SUMMER = 118
FALL = 121
SPRING = 122

# ---------------------------------------------------------------------------
# Sub-account for student org / college courses
# ---------------------------------------------------------------------------
ORGS_SUB_ACCOUNT_ID = 204


@dataclass(frozen=True)
class TermDefinition:
    """One logical term-run definition: how to fetch and filter its courses."""

    label: str

    # Term-based source
    canvas_term_id: int | None = None

    # Sub-account-based source (e.g. orgs)
    sub_account_id: int | None = None

    # Canvas-side search_term (matched against name, code, SIS ID)
    search_term: str | None = None

    # Client-side exclusions (substring match against name or SIS ID)
    exclude_search_terms: tuple[str, ...] = field(default_factory=tuple)

    # Client-side prefix inclusion: only courses whose SIS ID prefix
    # (characters between the 6-digit term code and the first hyphen)
    # match one of these values are kept.
    include_prefixes: tuple[str, ...] = field(default_factory=tuple)

    # Client-side GT subsession filter: "T1" or "T2" also includes
    # GT-prefix courses whose SIS ID contains -T1- / -T2-.
    gt_subsession: str | None = None

    # No-prefix course handling — see module docstring's prefix table.
    include_no_prefix: bool = False
    no_prefix_must_contain: tuple[str, ...] = field(default_factory=tuple)
    no_prefix_exclude_containing: tuple[str, ...] = field(default_factory=tuple)

    # Course number filters (UG <500 vs Grad >=500)
    min_course_number: int | None = None
    max_course_number: int | None = None

    # When True, org courses from ORGS_SUB_ACCOUNT_ID are fetched and
    # processed in the same run. Set only on the designated first
    # sub-term for each enrollment term ID.
    include_orgs: bool = False

    def __post_init__(self) -> None:
        """Validate field combinations, raising ValueError immediately on construction."""
        if self.canvas_term_id is None and self.sub_account_id is None:
            raise ValueError(
                f"TermDefinition '{self.label}' must have either "
                "canvas_term_id or sub_account_id."
            )
        if self.no_prefix_must_contain and self.no_prefix_exclude_containing:
            raise ValueError(
                f"TermDefinition '{self.label}': set either "
                "no_prefix_must_contain OR no_prefix_exclude_containing, not both."
            )
        if (self.no_prefix_must_contain or self.no_prefix_exclude_containing) \
                and not self.include_no_prefix:
            raise ValueError(
                f"TermDefinition '{self.label}': no_prefix_must_contain / "
                "no_prefix_exclude_containing require include_no_prefix=True."
            )


TERM_DEFINITIONS: dict[str, TermDefinition] = {
    # ── Student Organizations ───────────────────────────────────────────
    "orgs": TermDefinition(
        label="Student Organizations (sub-account 204)",
        sub_account_id=ORGS_SUB_ACCOUNT_ID,
    ),

    # ── Fall 2026 ────────────────────────────────────────────────────────
    "fall-main": TermDefinition(
        label="Fall 2026 — Main Campus",
        canvas_term_id=FALL,
        exclude_search_terms=("-GA", "-OL-2"),
        include_orgs=True,
    ),
    "fall-gaming": TermDefinition(
        label="Fall 2026 — Gaming / Austria",
        canvas_term_id=FALL,
        include_prefixes=("GA",),
    ),
    "fall-ol2": TermDefinition(
        label="Fall 2026 — Online Session 2",
        canvas_term_id=FALL,
        include_prefixes=("B2",),
        include_no_prefix=True,
        no_prefix_must_contain=("-OL-2",),
    ),

    # ── Spring 2027 ──────────────────────────────────────────────────────
    "spring-main": TermDefinition(
        label="Spring 2027 — Main Campus",
        canvas_term_id=SPRING,
        exclude_search_terms=("-GA", "-OL-2"),
        include_orgs=True,
    ),
    "spring-gaming": TermDefinition(
        label="Spring 2027 — Gaming / Austria",
        canvas_term_id=SPRING,
        include_prefixes=("GA",),
    ),
    "spring-ol2": TermDefinition(
        label="Spring 2027 — Online Session 2",
        canvas_term_id=SPRING,
        include_prefixes=("B2",),
        include_no_prefix=True,
        no_prefix_must_contain=("-OL-2",),
    ),

    # ── Summer 2026 — 6 runs matching the 6 start-date groups ─────────────
    "summer-grad-online-1": TermDefinition(
        label="Summer 2026 — Grad Online Session 1 (May 4)",
        canvas_term_id=SUMMER,
        include_prefixes=("GT", "GM", "B1", "C1", "J1", "P1"),
    ),
    "summer-on-ground": TermDefinition(
        label="Summer 2026 — On-Ground Long (May 12)",
        canvas_term_id=SUMMER,
        include_prefixes=("UL", "G1", "GC", "GN", "GA", "MI", "O1", "OU", "U1"),
        include_no_prefix=True,
        no_prefix_exclude_containing=("-OL-2",),
        include_orgs=True,
    ),
    "summer-gt-1": TermDefinition(
        label="Summer 2026 — GT On-Ground Session 1 (Jun 1)",
        canvas_term_id=SUMMER,
        include_prefixes=("T1",),
        gt_subsession="T1",
    ),
    "summer-on-ground-2": TermDefinition(
        label="Summer 2026 — On-Ground Session 2 (Jun 8)",
        canvas_term_id=SUMMER,
        include_prefixes=("U2",),
    ),
    "summer-gt-2": TermDefinition(
        label="Summer 2026 — GT On-Ground Session 2 (Jun 22)",
        canvas_term_id=SUMMER,
        include_prefixes=("T2",),
        gt_subsession="T2",
    ),
    "summer-online-session-2": TermDefinition(
        label="Summer 2026 — Online Session 2 (Jun 29)",
        canvas_term_id=SUMMER,
        include_prefixes=("O2", "B2", "C2", "J2"),
        include_no_prefix=True,
        no_prefix_must_contain=("-OL-2",),
    ),
}
