"""Ported from the reference's tests/core/test_modality.py, unchanged (module import path only)."""
from tools.lpi_management.core.modality import (
    date_category_from_section,
    modality_from_section,
    section_suffix_from_sis_id,
)


def test_modality_from_section():
    """OL means Online, HY means Hybrid, and anything else (NA, blank) is On-Ground."""
    assert modality_from_section("OL A") == "Online"
    assert modality_from_section("HY B") == "Hybrid"
    assert modality_from_section("A") == "On-Ground"
    assert modality_from_section("NA") == "On-Ground"  # night-course marker
    assert modality_from_section(None) == "On-Ground"  # blank -> no designation


def test_modality_from_section_is_case_insensitive():
    """Lowercase ol/hy tokens are still recognized."""
    assert modality_from_section("ol a") == "Online"
    assert modality_from_section("Hy B") == "Hybrid"


def test_section_suffix_from_sis_id_matches_the_stated_examples():
    """The Section is everything after -ABBR-NUM- in the SIS_ID, hyphens turned to spaces."""
    assert section_suffix_from_sis_id("202610-THE-101-B", "THE", "101") == "B"
    assert section_suffix_from_sis_id("202610GA-THE-101-GA-1", "THE", "101") == "GA 1"
    assert section_suffix_from_sis_id("202610-THE-101-OL-A", "THE", "101") == "OL A"


def test_section_suffix_from_sis_id_handles_night_classes():
    """A night-class SIS_ID ending in -NA yields "NA", not a blank."""
    assert section_suffix_from_sis_id("202610-BIO-237-NA", "BIO", "237") == "NA"


def test_section_suffix_from_sis_id_returns_none_when_marker_not_found():
    """A SIS_ID without the course marker returns None."""
    assert section_suffix_from_sis_id("garbage-value", "THE", "101") is None


def test_date_category_from_section():
    """Sections map to Online, Gaming, or On-Ground date rules, with Hybrid counted as On-Ground."""
    assert date_category_from_section("OL A") == "Online"
    assert date_category_from_section("GA 1") == "Gaming"
    assert date_category_from_section("GA") == "Gaming"
    assert date_category_from_section("HY A") == "On-Ground"
    assert date_category_from_section("A") == "On-Ground"
    assert date_category_from_section("NA") == "On-Ground"
    assert date_category_from_section(None) == "On-Ground"


def test_date_category_prefers_online_if_a_section_ever_has_both_tokens():
    """A section with both OL and GA tokens is treated as Online."""
    assert date_category_from_section("OL GA") == "Online"
