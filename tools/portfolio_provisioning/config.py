"""
Values that are hardcoded by design rather than pulled from the
environment — same rationale as delete_inactive's/publish_courses'
static ``CANVAS_ENV`` precedent: these matter enough (wrong root =
courses created in the wrong place) that they belong in versioned
code, reviewed in a PR, rather than a config value that's easy to
leave stale.

Update PORTFOLIO_ROOT_ACCOUNT_ID if the portfolio account structure is
ever re-rooted. Everything beneath it (colleges, departments) is
fetched at run time via GET /accounts/:id/sub_accounts?recursive=true
— see canvas_ops.py — so it never needs to be hardcoded here.

MATCH_CONFIDENCE_THRESHOLD is a plain module constant rather than a
Settings field, since it's a tool-specific tunable, not a credential —
same pattern as this tool's two hardcoded account IDs below.
"""

from __future__ import annotations

import os

# The Canvas account under which the entire college -> department
# sub-account tree lives. Hardcoded per institutional direction; the
# tree beneath it is always fetched fresh.
PORTFOLIO_ROOT_ACCOUNT_ID = 212

# The true institution root account, used for professor lookups
# (GET /accounts/:id/users?search_term=). Deliberately NOT the same
# as PORTFOLIO_ROOT_ACCOUNT_ID: a newly hired professor has no
# association with the portfolio sub-tree yet — that's what this tool
# is about to create — so searching PORTFOLIO_ROOT_ACCOUNT_ID would
# miss them. This is almost always account 1 in Canvas.
ROOT_ACCOUNT_ID = 1

# Minimum fuzzy-match score (0-100) to treat a single department
# candidate as a confident auto-match rather than requiring
# disambiguation. Overridable via env var for local tuning without a
# code change; the two account IDs above are NOT similarly
# overridable — see module docstring.
MATCH_CONFIDENCE_THRESHOLD = float(os.environ.get("PORTFOLIO_PROVISIONING_MATCH_THRESHOLD", "90.0"))


def course_code(login_id: str) -> str:
    """
    Build the new portfolio course's code from the professor's Canvas
    login ID (their username, e.g. 'AAult' for Anna Ault) — NOT their
    SIS user ID (that's a separate numeric field) and not something
    reconstructed from their display name. This matches the
    institution's actual existing convention exactly: login_id
    'AAult' -> course code 'P-aault'.

    This intentionally matches the course-code pattern that
    portfolio_copy's Faculty Awards / Tenure & Promotion profiles
    already expect on *existing* portfolios ('P-aault' is the
    code they strip/transform from). A newly-provisioned course here
    is the origin course those later copy jobs will pick up — keeping
    the pattern in sync matters more than it might look at first
    glance.
    """
    login_id = login_id.split("@")[0]  # defensive: some institutions use email-as-login
    return f"P-{login_id.strip().lower()}"


def course_name(full_name: str) -> str:
    """
    Build the new portfolio course's display name from the professor's
    full name.
    """
    return f"{full_name.strip()}'s Portfolio"
