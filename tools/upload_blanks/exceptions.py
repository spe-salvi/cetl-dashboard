"""Tool-local exceptions for upload_blanks."""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class SearchError(ElearningError):
    """A search can't be run as given (e.g. a course query that's too short). Shown to the user as a 422."""


class PlanError(ElearningError):
    """The assignment can't receive blank PDF uploads (no file uploads, or PDFs not allowed). Shown as a 422."""


class UploadError(ElearningError):
    """One student's file upload failed outside the Canvas API (e.g. the file host rejected it)."""
