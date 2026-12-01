"""
Dashboard metadata for portfolio_provisioning (name, description, required
Canvas permissions).

NOTE: no monorepo-wide tool-metadata convention exists yet (checked —
no other migrated tool under tools/ has a metadata.py of its own as of
this port). Kept as a plain dict, same as the reference project, for
whenever such a convention is introduced.
"""


def get_tool_metadata() -> dict:
    """Return this tool's (Portfolio Provisioning) dashboard metadata: description, required Canvas permissions, and what it produces."""
    return {
        "key": "portfolio_provisioning",
        "name": "Portfolio Provisioning",
        "description": (
            "Creates a new faculty portfolio course for a newly hired professor "
            "in the correct department sub-account (Canvas's account-level Course "
            "Template auto-applies), and enrolls the professor as an active "
            "teacher. Distinct from Portfolio Copy, which copies EXISTING "
            "portfolios into review sub-accounts — this tool provisions the "
            "original course those later copies are made from."
        ),
        "supports_dry_run": True,
        "supports_progress": True,  # batch mode streams progress via SSE
        "sensitive_data": ["Canvas API token", "Professor name/email/SIS ID"],
        "required_permissions": [
            "Canvas account/admin access",
            "Read sub-accounts (GET /api/v1/accounts/:id/sub_accounts)",
            "Search users (GET /api/v1/accounts/:id/users?search_term=)",
            "Create courses (POST /api/v1/accounts/:id/courses)",
            "Create enrollments (POST /api/v1/courses/:id/enrollments)",
        ],
        "outputs": [
            "Run result (professor, department, course code, new course ID)",
        ],
    }
