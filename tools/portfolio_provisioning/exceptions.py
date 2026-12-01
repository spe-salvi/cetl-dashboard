"""
Tool-local exceptions for portfolio_provisioning.

Ported from the reference's ``errors.py``, subclassing
``elearning_shared.exceptions.ElearningError`` in place of the reference's
own ``ProvisioningError`` base (its ``CanvasAPIError`` isn't needed here —
Canvas failures now raise the shared client's own ``CanvasApiError``).
"""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class DepartmentNotFoundError(ElearningError):
    """Raised when a department query doesn't match anything in the sub-account tree above the confidence threshold."""


class DepartmentAmbiguousError(ElearningError):
    """
    Raised (in non-interactive contexts) when a department query
    matches more than one sub-account above the confidence threshold
    and no candidate was selected. Carries the candidates so a caller
    can present them for disambiguation instead of failing outright.
    """

    def __init__(self, message: str, candidates: list) -> None:
        """Keep the scored department candidates alongside the message."""
        super().__init__(message)
        self.candidates = candidates


class UserNotFoundError(ElearningError):
    """Raised when a professor query returns no matching Canvas users."""


class UserAmbiguousError(ElearningError):
    """
    Raised (in non-interactive contexts) when a professor query matches
    more than one Canvas user and no candidate was selected. Carries
    the candidates so a caller can present them for disambiguation.
    """

    def __init__(self, message: str, candidates: list) -> None:
        """Keep the Canvas user candidates alongside the message."""
        super().__init__(message)
        self.candidates = candidates


class CourseCreationError(ElearningError):
    """Raised when Canvas fails to create the portfolio course, or doesn't return a course ID."""


class EnrollmentError(ElearningError):
    """Raised when enrolling the professor as teacher on the new course fails."""
