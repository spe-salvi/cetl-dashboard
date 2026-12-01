"""
metadata.py

Matches the plain-dict shape used by
``download_course_content/metadata.py`` (most recent convention; no
monorepo-wide tool-metadata contract exists yet).
"""


def get_tool_metadata() -> dict:
    """Return this tool's (Gradebook Export) dashboard metadata: description, required Canvas permissions, and what it produces."""
    return {
        "key": "gradebook_export",
        "name": "Gradebook Export",
        "description": (
            "Exports gradebook CSVs for all active Canvas courses in a term "
            "and packs them into a single AES-256 encrypted ZIP archive."
        ),
        "supports_dry_run": False,
        "supports_progress": True,  # streams progress via SSE
        "sensitive_data": [
            "Canvas API token",
            "Canvas session cookie / CSRF token",
            "Student grade data",
            "Archive encryption password",
        ],
        "required_permissions": [
            "List courses (GET /api/v1/accounts/:id/courses)",
            "Trigger gradebook export (POST /courses/:id/gradebook_csv — web session, not a documented API endpoint)",
            "Poll progress (GET /api/v1/progress/:id)",
            "Download files (GET /files/:id/download — web session)",
        ],
        "outputs": [
            "AES-256 encrypted ZIP archive of all gradebook CSVs",
        ],
    }
