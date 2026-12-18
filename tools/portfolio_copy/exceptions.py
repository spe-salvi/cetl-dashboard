"""
Tool-local exceptions for portfolio_copy.

Ported from the reference's ``errors.py``, subclassing
``elearning_shared.exceptions.ElearningError`` in place of the
reference's own ``PortfolioCopyError`` base — its ``CanvasAPIError``
isn't needed here, since Canvas failures now raise the shared client's
own ``CanvasApiError``.
"""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class CourseNotFoundError(ElearningError):
    """Raised when a course ID cannot be resolved to a real Canvas course."""


class PortfolioNotFoundError(ElearningError):
    """
    Raised when a username search returns no courses (search-mode
    profiles only, e.g. Tenure & Promotion). Typically means the
    faculty member has no portfolio in Canvas, or the email was wrong.
    """


class CourseCopyError(ElearningError):
    """
    Raised when a content migration (course copy) fails to be
    initiated, Canvas reports the migration itself as failed, or the
    migration doesn't finish within the configured timeout.
    """


class TargetAccountNotFoundError(ElearningError):
    """
    Raised at the start of a run when the target sub-account doesn't exist
    on the Canvas being used (e.g. made in live after beta/test were last
    refreshed). The message is written for the person running the tool.
    """


class UnknownProfileError(ElearningError):
    """Raised when a requested copy profile key doesn't match any profile in profiles.py."""
