"""
metadata.py

Matches the plain-dict shape used by portfolio_copy/portfolio_provisioning's
metadata.py (no monorepo-wide tool-metadata convention exists yet).
"""


def get_tool_metadata() -> dict:
    """Return this tool's (Course Content Downloader) dashboard metadata: description, required Canvas permissions, and what it produces."""
    return {
        "key": "download_course_content",
        "name": "Course Content Downloader",
        "description": (
            "Exports all Canvas courses for a given term as Common Cartridge "
            "(.imscc) files and packages them into an AES-256 encrypted ZIP archive."
        ),
        "supports_dry_run": False,
        "supports_progress": True,  # streams progress via SSE
        "sensitive_data": [
            "Canvas API token",
            "Course content",
            "Archive encryption password",
        ],
        "required_permissions": [
            "List courses (GET /api/v1/accounts/:id/courses)",
            "Trigger content export (POST /api/v1/courses/:id/content_exports)",
            "Poll export progress (GET /api/v1/progress/:id)",
            "Download attachment",
        ],
        "outputs": [
            "AES-256 encrypted ZIP of .imscc files, one per successfully-exported course",
        ],
    }
