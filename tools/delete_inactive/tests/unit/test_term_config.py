"""Unit tests for term_config.py's TermDefinition validation and the term data itself."""

from __future__ import annotations

from collections import Counter

import pytest

from tools.delete_inactive.term_config import (
    FALL,
    ORGS_SUB_ACCOUNT_ID,
    SPRING,
    SUMMER,
    TERM_DEFINITIONS,
    TermDefinition,
)


class TestTermDefinitionValidation:
    def test_requires_term_id_or_sub_account_id(self):
        """A definition with no course source is rejected at construction."""
        with pytest.raises(ValueError, match="canvas_term_id or sub_account_id"):
            TermDefinition(label="Bad")

    def test_both_no_prefix_filters_rejected(self):
        """must_contain and exclude_containing are mutually exclusive."""
        with pytest.raises(ValueError, match="not both"):
            TermDefinition(
                label="Bad", canvas_term_id=1, include_no_prefix=True,
                no_prefix_must_contain=("-OL-2",), no_prefix_exclude_containing=("-OL-2",),
            )

    def test_no_prefix_qualifier_requires_include_no_prefix(self):
        """A no-prefix qualifier without include_no_prefix=True is rejected."""
        with pytest.raises(ValueError, match="require include_no_prefix"):
            TermDefinition(label="Bad", canvas_term_id=1, no_prefix_must_contain=("-OL-2",))

    def test_exclude_containing_also_requires_include_no_prefix(self):
        """The exclude-containing qualifier has the same include_no_prefix requirement."""
        with pytest.raises(ValueError, match="require include_no_prefix"):
            TermDefinition(label="Bad", canvas_term_id=1, no_prefix_exclude_containing=("-OL-2",))

    def test_valid_definition_constructs(self):
        """A minimal term-based definition constructs fine."""
        td = TermDefinition(label="OK", canvas_term_id=1)
        assert td.label == "OK"

    def test_sub_account_only_definition_constructs(self):
        """A sub-account-scoped definition needs no term id."""
        assert TermDefinition(label="OK", sub_account_id=5).canvas_term_id is None


class TestTermDefinitions:
    def test_thirteen_keys(self):
        """The dict holds the reference code's 13 keys, not the 15 its README documented."""
        assert len(TERM_DEFINITIONS) == 13

    def test_orgs_is_sub_account_scoped(self):
        """'orgs' reads courses from the student-org sub-account, not a term."""
        assert TERM_DEFINITIONS["orgs"].sub_account_id == 204

    def test_summer_on_ground_key_matches_code_not_readme(self):
        """The key is 'summer-on-ground', not the README's 'summer-on-ground-1'."""
        assert "summer-on-ground" in TERM_DEFINITIONS
        assert "summer-on-ground-1" not in TERM_DEFINITIONS

    def test_documented_but_nonexistent_keys_are_absent(self):
        """Three README-only keys were never real and must not appear."""
        for phantom_key in ("summer-ug-online-1", "summer-ug-online-2", "summer-grad-online-2"):
            assert phantom_key not in TERM_DEFINITIONS

    def test_gt_subsession_terms_set_the_filter(self):
        """The two GT on-ground sub-terms carry their T1/T2 sub-session filter."""
        assert TERM_DEFINITIONS["summer-gt-1"].gt_subsession == "T1"
        assert TERM_DEFINITIONS["summer-gt-2"].gt_subsession == "T2"

    def test_every_term_based_key_uses_a_known_canvas_term(self):
        """Every term-based definition points at the configured SUMMER/FALL/SPRING term id."""
        for key, td in TERM_DEFINITIONS.items():
            if td.sub_account_id is None:
                assert td.canvas_term_id in {SUMMER, FALL, SPRING}, key

    def test_org_courses_are_swept_by_one_key_per_term(self):
        """include_orgs is set on exactly one key per Canvas term, so org courses aren't swept twice in a term."""
        org_terms = Counter(td.canvas_term_id for td in TERM_DEFINITIONS.values() if td.include_orgs)
        assert org_terms == Counter({FALL: 1, SPRING: 1, SUMMER: 1})

    def test_orgs_key_uses_the_org_sub_account_constant(self):
        """The 'orgs' key and include_orgs runs share one sub-account id."""
        assert TERM_DEFINITIONS["orgs"].sub_account_id == ORGS_SUB_ACCOUNT_ID

    def test_every_key_has_a_label(self):
        """Every term has a non-empty label for the dropdown."""
        assert all(td.label.strip() for td in TERM_DEFINITIONS.values())
