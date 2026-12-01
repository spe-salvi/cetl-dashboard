"""Unit tests for profiles.py's code/name transforms and profile lookup."""

from __future__ import annotations

import pytest

from tools.portfolio_copy.exceptions import UnknownProfileError
from tools.portfolio_copy.profiles import (
    FACULTY_AWARDS,
    TENURE_PROMOTION,
    _faculty_awards_code,
    _tenure_promotion_code,
    get_profile,
)


def test_faculty_awards_code_strips_p_prefix():
    """'P-' is swapped for 'FA-'."""
    assert _faculty_awards_code("P-SMITH-PORT") == "FA-SMITH-PORT"


def test_faculty_awards_code_handles_missing_prefix():
    """A code without 'P-' just gets 'FA-' prepended."""
    assert _faculty_awards_code("SMITH-PORT") == "FA-SMITH-PORT"


def test_faculty_awards_name_unchanged():
    """Faculty Awards copies keep the source name."""
    assert FACULTY_AWARDS.name_transform("Smith Portfolio") == "Smith Portfolio"


def test_tenure_promotion_code_strips_and_appends():
    """The first two characters are dropped and '-R' is appended."""
    assert _tenure_promotion_code("P-SMITH-PORT") == "SMITH-PORT-R"


def test_tenure_promotion_code_handles_short_code():
    """Python slicing is safe at any length — a 2-char code like 'P-' should become '-R', not 'P--R'."""
    assert _tenure_promotion_code("P-") == "-R"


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
    """An empty source code (Canvas sent null) still produces a code, 'FA-'."""
    assert _faculty_awards_code("") == "FA-"


def test_profile_destination_accounts():
    """Default destinations: Faculty Awards -> 362, Tenure & Promotion -> 368."""
    assert FACULTY_AWARDS.dest_sub_account_id == 362
    assert TENURE_PROMOTION.dest_sub_account_id == 368
