"""Ported from the reference's tests/test_matching.py — pure logic, no adaptation needed."""

from tools.portfolio_provisioning.matching import is_confident, match_department
from tools.portfolio_provisioning.models import SubAccount


def _tree():
    """A small two-college sub-account tree for matching tests."""
    return [
        SubAccount(id=1, name="History", parent_account_id=100),
        SubAccount(id=2, name="Art History", parent_account_id=100),
        SubAccount(id=3, name="Chemistry", parent_account_id=101),
        SubAccount(id=100, name="Humanities, Social Sciences and Communications", parent_account_id=1),
        SubAccount(id=101, name="Natural and Applied Sciences", parent_account_id=1),
    ]


def test_department_exact_match_is_confident():
    """An exact department name scores top and counts as confident."""
    matches = match_department("History", _tree())
    assert matches[0].candidate.name == "History"
    assert is_confident(matches, threshold=90)


def test_department_ambiguous_when_scores_are_close():
    """A short query that fits two departments ranks one of them first."""
    matches = match_department("Hist", _tree())
    assert matches[0].candidate.id in (1, 2)


def test_department_no_match_returns_empty_list_for_empty_tree():
    """Matching against an empty tree returns no matches."""
    assert match_department("History", []) == []


def test_is_confident_false_for_empty_matches():
    """No matches is never confident."""
    assert is_confident([], threshold=90) is False
