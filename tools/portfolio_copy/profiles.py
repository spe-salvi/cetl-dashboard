"""
profiles.py

Defines every portfolio-copy "profile" this tool supports. A profile
bundles everything that differs between use cases:

- how source portfolios are found (list entire sub-accounts, or search
  by username for a given list of emails)
- how the destination course's code and name are built from the source
- which sub-account the copies are deposited into

This tool started as two separate, near-identical scripts — one for
Faculty Awards, one for Tenure & Promotion review — that differed only
in these respects. Merging them into one tool driven by profiles here
means a bug fix in the shared copy/polling/retry logic only needs to
happen once.

Ported essentially verbatim from the reference's ``config/profiles.py``
into a tool-local module (hardcoded in versioned code, not ``.env`` —
same rationale as portfolio_provisioning's ``config.py``): sub-account
and root-account IDs matter enough (wrong destination = courses created
in the wrong place) that they belong in a PR-reviewed code change, not
a config value that's easy to leave stale. Update them here each cycle.
IDs can be found in Canvas Admin > Sub-accounts, or via
GET /api/v1/accounts/:id/sub_accounts.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Literal, Optional

from tools.portfolio_copy.exceptions import UnknownProfileError


@dataclass(frozen=True)
class CopyProfile:
    """
    One named portfolio-copy configuration.

    source_mode == "sub_accounts":
        Every course in each of `source_sub_accounts` is copied.
        `emails` is not used for this mode.

    source_mode == "search":
        `root_account_id` is searched by username (derived from each
        email in the caller-supplied list) for a matching portfolio
        course. Requires an `emails` list to be passed to the service
        at run time — there's no fixed course list to fall back to.
    """

    key: str
    label: str
    source_mode: Literal["sub_accounts", "search"]
    dest_sub_account_id: int
    code_transform: Callable[[str], str]
    name_transform: Callable[[str], str]
    source_sub_accounts: Optional[dict[str, int]] = None
    root_account_id: Optional[int] = None
    # Profiles whose leading "P-" a run may swap for another prefix (see
    # with_code_prefix) set this to the prefix their codes keep by default,
    # which the form shows and pre-fills. None = the code format is fixed.
    default_code_prefix: Optional[str] = None
    # Added to the end of every new course code, with or without a custom
    # prefix (Tenure & Promotion's '-R').
    code_suffix: str = ""
    # Whether a run may use overwrite: delete old destination courses whose
    # code matches a new copy's, once that copy has succeeded.
    supports_overwrite: bool = False


def prefixed_code_transform(prefix: str, suffix: str = "") -> Callable[[str], str]:
    """
    A code transform that swaps a leading 'P-' for `prefix` and appends
    `suffix`: with 'FA-', 'P-SMITH-PORT' -> 'FA-SMITH-PORT'; with 'TP-'
    and '-R', 'P-SMITH-PORT' -> 'TP-SMITH-PORT-R'. A code not starting
    with 'P-' just gets `prefix` prepended as-is.
    """
    def transform(original_code: str) -> str:
        stripped = original_code[2:] if original_code.startswith("P-") else original_code
        return f"{prefix}{stripped}{suffix}"

    return transform


def with_code_prefix(profile: CopyProfile, prefix: str) -> CopyProfile:
    """
    A copy of `profile` whose new course codes use `prefix` instead of its
    default (the profile's code_suffix is kept). Only for profiles that
    have a default_code_prefix; the shared module-level profile is left
    unchanged.
    """
    if profile.default_code_prefix is None:
        raise ValueError(f"The '{profile.key}' profile does not take a course code prefix.")
    return replace(profile, code_transform=prefixed_code_transform(prefix, profile.code_suffix))


# ---------------------------------------------------------------------------
# Faculty Awards
# ---------------------------------------------------------------------------

def _faculty_awards_code(original_code: str) -> str:
    """
    By default Faculty Awards copies keep the source code unchanged
    ('P-SMITH-PORT' stays 'P-SMITH-PORT'). A run can swap the 'P-' for
    another prefix with with_code_prefix.
    """
    return original_code


def _faculty_awards_name(original_name: str) -> str:
    """Faculty Awards copies keep the original course name unchanged."""
    return original_name


FACULTY_AWARDS = CopyProfile(
    key="faculty_awards",
    label="Faculty Awards",
    source_mode="sub_accounts",
    dest_sub_account_id=362,
    code_transform=_faculty_awards_code,
    name_transform=_faculty_awards_name,
    default_code_prefix="P-",
    source_sub_accounts={
        "HSS Portfolios": 213,
        "Natural and Applied Science Portfolios": 215,
        "Professional Programs Portfolios": 216,
        "Theology and Philosophy Portfolios": 214,
    },
)


# ---------------------------------------------------------------------------
# Tenure & Promotion
# ---------------------------------------------------------------------------

def _tenure_promotion_code(original_code: str) -> str:
    """
    By default the source code is kept, 'P-' included, and '-R' is
    appended: 'P-SMITH-PORT' -> 'P-SMITH-PORT-R'. A run can swap the
    'P-' for another prefix with with_code_prefix.
    """
    return f"{original_code}-R"


def _tenure_promotion_name(original_name: str) -> str:
    """Tenure & Promotion copies get ' R' appended to the course name."""
    return f"{original_name} R"


TENURE_PROMOTION = CopyProfile(
    key="tenure_promotion",
    label="Tenure & Promotion",
    source_mode="search",
    dest_sub_account_id=368,
    code_transform=_tenure_promotion_code,
    name_transform=_tenure_promotion_name,
    default_code_prefix="P-",
    code_suffix="-R",
    supports_overwrite=True,
    root_account_id=1,
)


PROFILES: dict[str, CopyProfile] = {
    profile.key: profile for profile in (FACULTY_AWARDS, TENURE_PROMOTION)
}


def get_profile(key: str) -> CopyProfile:
    """Look up a profile by key. Raises UnknownProfileError (listing valid keys) if the key is unrecognized."""
    profile = PROFILES.get(key)
    if profile is None:
        available = ", ".join(PROFILES.keys())
        raise UnknownProfileError(f"Unknown profile '{key}'. Available: {available}")
    return profile
