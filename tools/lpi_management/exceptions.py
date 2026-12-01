"""exceptions.py — custom exceptions for lpi_management, ported from the reference's errors.py and adapted onto the shared ElearningError hierarchy."""

from elearning_shared.exceptions import ElearningError


class SectionMasterError(ElearningError):
    """Something is wrong with the uploaded Section Master file itself."""


class LpiManagementError(ElearningError):
    """Generic pipeline failure not covered by a more specific exception below."""
