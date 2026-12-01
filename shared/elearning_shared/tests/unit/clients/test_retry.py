"""Unit tests for the retry decorator."""

from __future__ import annotations

import asyncio

import pytest

from elearning_shared.clients.retry import retryable


class _TransientError(Exception):
    """Attribute-tagged transient error for tests."""

    is_transient = True


class _PermanentError(Exception):
    """Explicitly non-transient error."""

    is_transient = False


class _UntaggedError(Exception):
    """No is_transient attribute at all."""


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real backoff sleep to keep tests fast and deterministic."""

    async def fake_sleep(_delay):
        return None

    monkeypatch.setattr(
        "elearning_shared.clients.retry.asyncio.sleep",
        fake_sleep,
    )


class TestBasicBehavior:
    async def test_success_on_first_try(self, no_sleep):
        """A call that succeeds first time runs once."""
        calls = 0

        @retryable(max_attempts=3, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            return "ok"

        assert await op() == "ok"
        assert calls == 1

    async def test_preserves_wrapped_name(self):
        """The wrapper keeps the wrapped function's name."""
        @retryable(max_attempts=1)
        async def specific_operation():
            return None

        assert specific_operation.__name__ == "specific_operation"

    async def test_passes_args_and_kwargs(self, no_sleep):
        """Positional and keyword arguments are passed through."""
        @retryable(max_attempts=1)
        async def add(a, b, *, c=0):
            return a + b + c

        assert await add(1, 2, c=3) == 6


class TestRetryDecision:
    async def test_retries_on_is_transient_attribute(self, no_sleep):
        """An error with is_transient=True is retried until success."""
        calls = 0

        @retryable(max_attempts=3, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            if calls < 3:
                raise _TransientError("try again")
            return "ok"

        assert await op() == "ok"
        assert calls == 3

    async def test_does_not_retry_on_is_transient_false(self, no_sleep):
        """An error with is_transient=False is raised immediately."""
        calls = 0

        @retryable(max_attempts=5, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            raise _PermanentError("gone forever")

        with pytest.raises(_PermanentError):
            await op()
        assert calls == 1

    async def test_does_not_retry_on_untagged_exception(self, no_sleep):
        """An error with no is_transient attribute is raised immediately."""
        calls = 0

        @retryable(max_attempts=5, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            raise _UntaggedError("no attribute")

        with pytest.raises(_UntaggedError):
            await op()
        assert calls == 1

    async def test_retries_on_retry_on_type(self, no_sleep):
        """An exception type listed in retry_on is retried."""
        calls = 0

        @retryable(
            max_attempts=3,
            base_delay=0.001,
            retry_on=(_UntaggedError,),
        )
        async def op():
            nonlocal calls
            calls += 1
            if calls < 2:
                raise _UntaggedError("bad")
            return "ok"

        assert await op() == "ok"
        assert calls == 2

    async def test_retry_on_and_attribute_both_work(self, no_sleep):
        """retry_on types and is_transient errors are both retried in one run."""
        calls = 0

        @retryable(
            max_attempts=5,
            base_delay=0.001,
            retry_on=(_UntaggedError,),
        )
        async def op():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise _UntaggedError("first")
            if calls == 2:
                raise _TransientError("second")
            return "ok"

        assert await op() == "ok"
        assert calls == 3


class TestExhaustion:
    async def test_reraises_after_max_attempts(self, no_sleep):
        """After max_attempts the last error is re-raised."""
        calls = 0

        @retryable(max_attempts=3, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            raise _TransientError(f"failure {calls}")

        with pytest.raises(_TransientError, match="failure 3"):
            await op()
        assert calls == 3

    async def test_max_attempts_one_disables_retry(self, no_sleep):
        """max_attempts=1 means no retries at all."""
        calls = 0

        @retryable(max_attempts=1, base_delay=0.001)
        async def op():
            nonlocal calls
            calls += 1
            raise _TransientError("one shot")

        with pytest.raises(_TransientError):
            await op()
        assert calls == 1


class TestBackoffBounds:
    async def test_sleep_capped_at_max_delay(self, monkeypatch):
        """No sleep is longer than max_delay."""
        sleeps: list[float] = []

        async def fake_sleep(delay):
            sleeps.append(delay)

        monkeypatch.setattr(
            "elearning_shared.clients.retry.asyncio.sleep",
            fake_sleep,
        )

        @retryable(
            max_attempts=5,
            base_delay=10.0,
            max_delay=1.0,  # much smaller than base_delay * 2**N
        )
        async def op():
            raise _TransientError("keep going")

        with pytest.raises(_TransientError):
            await op()

        assert sleeps  # at least one retry happened
        assert all(s <= 1.0 for s in sleeps), f"exceeded cap: {sleeps}"

    async def test_sleeps_are_nonnegative(self, monkeypatch):
        """Sleeps are never negative."""
        sleeps: list[float] = []

        async def fake_sleep(delay):
            sleeps.append(delay)

        monkeypatch.setattr(
            "elearning_shared.clients.retry.asyncio.sleep",
            fake_sleep,
        )

        @retryable(max_attempts=4, base_delay=0.5, max_delay=5.0)
        async def op():
            raise _TransientError("keep going")

        with pytest.raises(_TransientError):
            await op()

        assert all(s >= 0 for s in sleeps)


class _ThrottledError(Exception):
    """Transient error that carries a server-requested wait, like RateLimitError."""

    is_transient = True

    def __init__(self, retry_after):
        """Store the server-requested wait."""
        super().__init__("throttled")
        self.retry_after = retry_after


class TestRetryAfter:
    @pytest.fixture
    def sleeps(self, monkeypatch):
        """Record every backoff sleep instead of actually sleeping."""
        recorded: list[float] = []

        async def fake_sleep(delay):
            recorded.append(delay)

        monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)
        return recorded

    async def test_waits_at_least_retry_after(self, sleeps):
        """A retry_after on the exception sets a floor under the jittered delay."""
        @retryable(max_attempts=2, base_delay=0.001, max_delay=30.0)
        async def op():
            raise _ThrottledError(retry_after=5)

        with pytest.raises(_ThrottledError):
            await op()
        assert sleeps == [5.0]

    async def test_retry_after_is_capped_at_max_delay(self, sleeps):
        """A huge Retry-After is clipped to max_delay so one job can't stall forever."""
        @retryable(max_attempts=2, base_delay=0.001, max_delay=3.0)
        async def op():
            raise _ThrottledError(retry_after=600)

        with pytest.raises(_ThrottledError):
            await op()
        assert sleeps == [3.0]

    @pytest.mark.parametrize("value", [None, 0, -1, "10"])
    async def test_missing_or_invalid_retry_after_uses_normal_backoff(self, sleeps, value):
        """None, zero, negative or non-numeric retry_after falls back to plain jitter."""
        @retryable(max_attempts=2, base_delay=0.5, max_delay=30.0)
        async def op():
            raise _ThrottledError(retry_after=value)

        with pytest.raises(_ThrottledError):
            await op()
        assert len(sleeps) == 1 and 0 <= sleeps[0] <= 0.5


class TestValidation:
    def test_max_attempts_below_one_raises(self):
        """max_attempts=0 is rejected."""
        with pytest.raises(ValueError, match="max_attempts"):
            retryable(max_attempts=0)

    def test_negative_max_attempts_raises(self):
        """A negative max_attempts is rejected."""
        with pytest.raises(ValueError, match="max_attempts"):
            retryable(max_attempts=-1)
