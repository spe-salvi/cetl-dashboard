"""Tool-local exceptions for publish_courses."""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class TermResolutionError(ElearningError):
    """Raised when a term id/name can't be resolved to exactly one Canvas term."""
