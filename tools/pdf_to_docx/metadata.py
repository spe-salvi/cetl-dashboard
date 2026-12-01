"""
metadata.py

Matches the plain-dict shape used by the other ported tools' metadata.py
(no monorepo-wide tool-metadata convention exists yet).
"""


def get_tool_metadata() -> dict:
    """Return this tool's (PDF to DOCX Converter) dashboard metadata."""
    return {
        "key": "pdf_to_docx",
        "name": "PDF to DOCX Converter",
        "description": "Converts an uploaded PDF file to DOCX format using pdf2docx.",
        "supports_dry_run": False,
        "supports_progress": False,  # single synchronous request/response, no job registry
        "sensitive_data": ["Uploaded document contents"],
        "required_permissions": [],  # no Canvas involvement — the one tool in this migration that's fully offline
        "outputs": ["DOCX file returned directly as a download"],
    }
