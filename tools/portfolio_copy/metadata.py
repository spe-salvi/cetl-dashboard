"""
metadata.py

NOTE: no monorepo-wide tool-metadata convention exists yet (checked —
matches the same plain-dict shape used by portfolio_provisioning/metadata.py,
built earlier this session).
"""


def get_tool_metadata() -> dict:
    """Return this tool's (Portfolio Copy) dashboard metadata: description, required Canvas permissions, and what it produces. Covers both the Faculty Awards and Tenure & Promotion profiles."""
    return {
        "key": "portfolio_copy",
        "name": "Portfolio Copy",
        "description": (
            "Copies EXISTING faculty portfolio courses into a review sub-account. "
            "Supports two profiles: Faculty Awards (copies every portfolio in "
            "configured department sub-accounts, keeping the 'P-' code prefix or a custom one) and "
            "Tenure & Promotion (looks up portfolios by email and copies them "
            "keeping the 'P-' code prefix or a custom one, with a '-R' code suffix). Distinct from Portfolio Provisioning, "
            "which creates the original portfolio course this tool later copies."
        ),
        "supports_dry_run": True,
        "supports_progress": True,  # streams progress via SSE
        "sensitive_data": ["Canvas API token", "Faculty email addresses", "Course content"],
        "required_permissions": [
            "Canvas account/admin access",
            "Read courses (GET /api/v1/accounts/:id/courses)",
            "Search courses by username (GET /api/v1/accounts/:id/courses?search_term=)",
            "Create courses (POST /api/v1/accounts/:id/courses)",
            "Initiate content migrations (POST /api/v1/courses/:id/content_migrations)",
        ],
        "outputs": [
            "Run result (per-portfolio source/destination course, success/failure)",
        ],
    }
