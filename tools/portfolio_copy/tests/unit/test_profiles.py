"""Unit tests for profiles.py's code/name transforms and profile lookup."""

from __future__ import annotations

import dataclasses

import pytest

from tools.portfolio_copy.exceptions import UnknownProfileError
from tools.portfolio_copy.profiles import (
    FACULTY_AWARDS,
    TENURE_PROMOTION,
    _faculty_awards_code,
    _tenure_promotion_code,
    get_profile,
    prefixed_code_transform,
    with_code_prefix,
)


@pytest.mark.parametrize("code, expected", [
    ("P-SMITH-PORT", "FA27-SMITH-PORT"),
    ("SMITH-PORT", "FA27-SMITH-PORT"),
    ("", "FA27-"),
])
def test_prefixed_code_transform(code, expected):
    """A custom prefix swaps a leading 'P-' (or is prepended when there is none)."""
    assert prefixed_code_transform("FA27-")(code) == expected


def test_with_code_prefix_returns_a_changed_copy():
    """with_code_prefix changes only the code transform, and leaves the shared profile alone."""
    custom = with_code_prefix(FACULTY_AWARDS, "AW-")
    assert custom.code_transform("P-SMITH-PORT") == "AW-SMITH-PORT"
    assert custom.dest_sub_account_id == FACULTY_AWARDS.dest_sub_account_id
    assert FACULTY_AWARDS.code_transform("P-SMITH-PORT") == "P-SMITH-PORT"


def test_with_code_prefix_refuses_fixed_format_profile():
    """A profile with no default prefix can't take one."""
    fixed = dataclasses.replace(FACULTY_AWARDS, default_code_prefix=None)
    with pytest.raises(ValueError):
        with_code_prefix(fixed, "X-")


def test_with_code_prefix_keeps_tenure_promotion_suffix():
    """A Tenure & Promotion prefix swaps the P- but keeps the -R suffix."""
    assert TENURE_PROMOTION.default_code_prefix == "P-"
    custom = with_code_prefix(TENURE_PROMOTION, "TP-")
    assert custom.code_transform("P-SMITH-PORT") == "TP-SMITH-PORT-R"
    assert custom.code_transform("SMITH-PORT") == "TP-SMITH-PORT-R"
    assert TENURE_PROMOTION.code_transform("P-SMITH-PORT") == "P-SMITH-PORT-R"


def test_faculty_awards_code_keeps_p_prefix():
    """By default the source code, P- included, is kept."""
    assert _faculty_awards_code("P-SMITH-PORT") == "P-SMITH-PORT"
    assert FACULTY_AWARDS.default_code_prefix == "P-"


def test_faculty_awards_code_handles_missing_prefix():
    """A code without 'P-' is also kept as it is."""
    assert _faculty_awards_code("SMITH-PORT") == "SMITH-PORT"


def test_faculty_awards_name_unchanged():
    """Faculty Awards copies keep the source name."""
    assert FACULTY_AWARDS.name_transform("Smith Portfolio") == "Smith Portfolio"


def test_tenure_promotion_code_keeps_p_and_appends():
    """By default the source code, P- included, is kept and '-R' is appended."""
    assert _tenure_promotion_code("P-SMITH-PORT") == "P-SMITH-PORT-R"


def test_tenure_promotion_code_handles_short_code():
    """A 2-char code like 'P-' is kept as it is: 'P--R'."""
    assert _tenure_promotion_code("P-") == "P--R"


def test_tenure_promotion_name_appends_r():
    """Tenure & Promotion copies get ' R' added to the name."""
    assert TENURE_PROMOTION.name_transform("Smith Portfolio") == "Smith Portfolio R"


def test_get_profile_returns_known_profile():
    """Both profile keys resolve to their profile objects."""
    assert get_profile("faculty_awards") is FACULTY_AWARDS
    assert get_profile("tenure_promotion") is TENURE_PROMOTION


def test_get_profile_raises_on_unknown_key():
    """An unknown key raises UnknownProfileError."""
    with pytest.raises(UnknownProfileError, match="Unknown profile"):
        get_profile("nonexistent")


def test_faculty_awards_source_mode_is_sub_accounts():
    """Faculty Awards scans configured sub-accounts."""
    assert FACULTY_AWARDS.source_mode == "sub_accounts"
    assert FACULTY_AWARDS.source_sub_accounts


def test_tenure_promotion_source_mode_is_search():
    """Tenure & Promotion searches the root account by username."""
    assert TENURE_PROMOTION.source_mode == "search"
    assert TENURE_PROMOTION.root_account_id is not None


def test_tenure_promotion_code_handles_empty_code():
    """An empty source code (Canvas sent null) still produces a code, '-R'."""
    assert _tenure_promotion_code("") == "-R"


def test_faculty_awards_code_handles_empty_code():
    """An empty source code (Canvas sent null) stays empty."""
    assert _faculty_awards_code("") == ""


def test_profile_destination_accounts():
    """Default destinations: Faculty Awards -> 362, Tenure & Promotion -> 368."""
    assert FACULTY_AWARDS.dest_sub_account_id == 362
    assert TENURE_PROMOTION.dest_sub_account_id == 368
