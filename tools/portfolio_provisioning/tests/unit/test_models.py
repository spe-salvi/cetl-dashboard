"""Basic sanity tests for the tool's plain dataclasses and config helpers."""

from tools.portfolio_provisioning.config import course_code, course_name
from tools.portfolio_provisioning.models import ProvisionRequest, ProvisionResult


def test_course_code_from_login_id():
    """The course code is 'P-' plus the lower-cased login ID."""
    assert course_code("AAult") == "P-aault"


def test_course_code_strips_email_domain():
    """An email-style login loses its domain in the course code."""
    assert course_code("aault@school.edu") == "P-aault"


def test_course_name():
    """The course name is the professor's name plus "'s Portfolio"."""
    assert course_name("Anna Ault") == "Anna Ault's Portfolio"


def test_provision_result_defaults():
    """A fresh ProvisionResult is neither a success nor needs review."""
    result = ProvisionResult(request=ProvisionRequest(professor_query="x", department_query="y"))
    assert result.success is False
    assert result.needs_review is False
    assert result.candidates is None
