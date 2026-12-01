"""Unit tests for the exception hierarchy."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import (
    CanvasApiError,
    ConfigError,
    ElearningError,
    LtiError,
    LtiIdNotFoundError,
    LtiSessionError,
    RateLimitError,
)


class TestHierarchy:
    """Every application error traces back to ElearningError."""

    @pytest.mark.parametrize(
        "cls",
        [
            ConfigError,
            CanvasApiError,
            RateLimitError,
            LtiError,
            LtiSessionError,
            LtiIdNotFoundError,
        ],
    )
    def test_all_inherit_from_elearning_error(self, cls):
        """Every error type inherits from ElearningError."""
        assert issubclass(cls, ElearningError)

    def test_rate_limit_is_canvas_api_error(self):
        """RateLimitError is a kind of CanvasApiError."""
        assert issubclass(RateLimitError, CanvasApiError)

    def test_lti_subclasses_are_lti_errors(self):
        """LtiSessionError and LtiIdNotFoundError are LtiErrors."""
        assert issubclass(LtiSessionError, LtiError)
        assert issubclass(LtiIdNotFoundError, LtiError)

    def test_canvas_and_lti_are_siblings(self):
        """Canvas and LTI errors are separate branches of the tree."""
        assert not issubclass(CanvasApiError, LtiError)
        assert not issubclass(LtiError, CanvasApiError)


class TestCatching:
    @pytest.mark.parametrize(
        "cls",
        [ConfigError, CanvasApiError, RateLimitError, LtiSessionError, LtiIdNotFoundError],
    )
    def test_can_catch_all_with_elearning_error(self, cls):
        """except ElearningError catches every subtype."""
        with pytest.raises(ElearningError):
            raise cls("boom")

    def test_can_catch_rate_limit_as_canvas_api_error(self):
        """except CanvasApiError also catches RateLimitError."""
        with pytest.raises(CanvasApiError):
            raise RateLimitError("429")

    def test_specific_catch_wins_before_general(self):
        """A more specific except clause runs before a general one."""
        try:
            raise RateLimitError("429")
        except RateLimitError as exc:
            assert str(exc) == "429"
        except ElearningError:  # pragma: no cover
            pytest.fail("Should have been caught by RateLimitError first")


class TestCanvasApiErrorAttributes:
    """CanvasApiError carries status_code and is_transient for the retry decorator."""

    def test_defaults_are_non_transient_no_status(self):
        """A bare CanvasApiError has no status and is not transient."""
        exc = CanvasApiError("boom")
        assert exc.status_code is None
        assert exc.is_transient is False

    def test_can_mark_transient(self):
        """is_transient=True can be set by the caller."""
        exc = CanvasApiError("5xx", status_code=502, is_transient=True)
        assert exc.status_code == 502
        assert exc.is_transient is True

    def test_can_mark_permanent(self):
        """is_transient=False can be set explicitly."""
        exc = CanvasApiError("404", status_code=404, is_transient=False)
        assert exc.status_code == 404
        assert exc.is_transient is False

    def test_message_still_carries(self):
        """The message is kept alongside the extra attributes."""
        exc = CanvasApiError("something failed", status_code=500, is_transient=True)
        assert str(exc) == "something failed"


class TestRateLimitError:
    """RateLimitError is always transient with a 429 status."""

    def test_is_always_transient(self):
        """RateLimitError is always transient."""
        assert RateLimitError("hit ceiling").is_transient is True

    def test_status_code_is_429(self):
        """RateLimitError always has status 429."""
        assert RateLimitError().status_code == 429

    def test_retry_after_and_url_default_to_none(self):
        """The old one-argument form still works and leaves the new fields empty."""
        exc = RateLimitError("hit ceiling")
        assert exc.retry_after is None
        assert exc.url is None

    def test_carries_retry_after_and_url(self):
        """retry_after and url are stored when given."""
        exc = RateLimitError("slow down", retry_after=2.5, url="https://canvas.test/api/v1/x")
        assert exc.retry_after == 2.5
        assert exc.url == "https://canvas.test/api/v1/x"


class TestUsage:
    def test_carries_message(self):
        """str() of the error is its message."""
        exc = ConfigError("missing FOO")
        assert str(exc) == "missing FOO"

    def test_can_be_raised_with_no_message(self):
        """An error can be raised with no message."""
        with pytest.raises(ElearningError):
            raise ElearningError()
