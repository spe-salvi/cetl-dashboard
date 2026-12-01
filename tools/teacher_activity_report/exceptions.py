"""Tool-local exceptions for teacher_activity_report."""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class TeacherActivityCanvasError(ElearningError):
    """Raised when the Canvas REST API returns an error or the request fails, after retries are exhausted."""


class ScrapingError(ElearningError):
    """
    Raised when the teacher-activity HTML page cannot be fetched or parsed.

    Most commonly means the session cookie has expired — Canvas redirects
    to its login page instead of serving the activity table.
    """
