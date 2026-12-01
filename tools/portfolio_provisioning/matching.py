"""
Fuzzy-matching helpers for department (sub-account tree) resolution
only. Professor resolution does NOT use fuzzy scoring — see
service.py's resolve_professor() — because Canvas's own search_term
already does the matching server-side (name, SIS ID, login ID,
email), and a returned result set collapses to a simple count-based
decision (0 = not found, 1 = confident, 2+ = ambiguous) without
needing a client-side score to break ties. Client-side fuzzy matching
only earns its keep here for departments, where there's no
server-side search endpoint at all — the entire sub-account tree has
to be matched locally.

Ported verbatim from the reference's ``app/matching.py`` — pure logic,
no monorepo-specific dependencies beyond rapidfuzz.
"""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz, process

from tools.portfolio_provisioning.models import SubAccount


@dataclass
class ScoredMatch:
    """A candidate plus its fuzzy-match score (0-100)."""

    candidate: SubAccount
    score: float


def match_department(
    query: str,
    tree: list[SubAccount],
    limit: int = 5,
) -> list[ScoredMatch]:
    """
    Score every sub-account in `tree` against `query` and return the
    top `limit` matches, highest score first. Matches on the
    sub-account name alone — callers decide what score counts as
    confident (see resolve_department in service.py).
    """
    if not tree:
        return []

    choices = {sa.id: sa.name for sa in tree}
    by_id = {sa.id: sa for sa in tree}

    results = process.extract(
        query,
        choices,
        scorer=fuzz.WRatio,
        limit=limit,
    )
    # rapidfuzz's dict form yields (matched_string, score, key)
    return [
        ScoredMatch(candidate=by_id[key], score=score)
        for _match_str, score, key in results
    ]


def is_confident(matches: list[ScoredMatch], threshold: float) -> bool:
    """
    True if there's exactly one match, or the top match clears
    `threshold` and is clearly ahead of the runner-up (>= 5 points) —
    otherwise disambiguation is needed. Used for department matching
    only; see module docstring for why professor resolution doesn't
    need this.
    """
    if not matches:
        return False
    if len(matches) == 1:
        return matches[0].score >= threshold
    top, runner_up = matches[0], matches[1]
    return top.score >= threshold and (top.score - runner_up.score) >= 5
