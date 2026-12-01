"""Tool-local exceptions for delete_inactive."""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class UnknownTermKeyError(ElearningError):
    """Raised when a requested term_key isn't in TERM_DEFINITIONS."""


class CutoffParseError(ElearningError):
    """Raised when a cutoff string can't be parsed as an ISO 8601 date/datetime."""
