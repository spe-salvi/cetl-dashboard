"""
metadata.py

Matches the plain-dict shape used by the other ported tools' metadata.py
(no monorepo-wide tool-metadata convention exists yet — see
tools/pdf_to_docx/metadata.py, the most recent example).
"""


def get_tool_metadata() -> dict:
    """Return this tool's (LPI Management) dashboard metadata."""
    return {
        "key": "lpi_management",
        "name": "LPI Management",
        "description": (
            "Builds the IASystems course-evaluation Request List from a raw Section "
            "Master export, historical evaluation-form CSVs, and the Nat Sci Core "
            "course list — assigns each section's Form, computes its evaluation "
            "window dates, and splits the result into Gaming/Online/On-Ground CSVs "
            "plus a multi-instructor manual-review file."
        ),
        "supports_dry_run": False,
        "supports_progress": False,  # single synchronous request/response, no job registry
        "sensitive_data": ["Uploaded Section Master and evaluation history file contents"],
        "required_permissions": ["Canvas: read users (bulk instructor SIS ID -> name lookup)"],
        "outputs": [
            "Zip archive: request_list_gaming.csv, request_list_online.csv, "
            "request_list_on_ground.csv, multi_instructor_review.xlsx (if non-empty)"
        ],
    }
