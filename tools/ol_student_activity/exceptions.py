"""Tool-local exceptions for ol_student_activity. Raising one inside a job marks that job FAILED with the message."""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class TermResolutionError(ElearningError):
    """Raised when a term id/name can't be resolved to exactly one Canvas term."""
