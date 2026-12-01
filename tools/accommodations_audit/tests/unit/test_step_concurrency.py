"""
Unit tests for running audit steps several at a time
(``orchestration._run_bounded`` and ``_step_concurrency``).
"""

from __future__ import annotations

import asyncio

import pytest

from tools.accommodations_audit import orchestration
from tools.accommodations_audit.orchestration import (
    DEFAULT_STEP_CONCURRENCY,
    _run_bounded,
    _step_concurrency,
)


class TestRunBounded:
    """_run_bounded: bounded, ordered, and fails like a plain loop would."""

    async def test_results_keep_input_order(self):
        """Later items that finish first still land in their own slot."""
        async def work(n):
            await asyncio.sleep(0.01 * (5 - n))
            return n * 10

        assert await _run_bounded([1, 2, 3, 4], work, limit=4) == [10, 20, 30, 40]

    async def test_never_more_than_limit_at_once(self):
        """The semaphore caps how many items are in flight."""
        running = 0
        peak = 0

        async def work(_n):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

        await _run_bounded(list(range(12)), work, limit=3)
        assert peak == 3

    async def test_on_done_called_once_per_item(self):
        """Every finished item is reported (progress events depend on it)."""
        seen = []

        async def work(n):
            return n

        await _run_bounded([1, 2, 3], work, limit=2, on_done=seen.append)
        assert sorted(seen) == [1, 2, 3]

    async def test_first_error_is_raised_unwrapped(self):
        """A failing item surfaces as its own exception, not an ExceptionGroup."""
        async def work(n):
            if n == 2:
                raise ValueError("course 2 failed")
            return n

        with pytest.raises(ValueError, match="course 2 failed"):
            await _run_bounded([1, 2, 3], work, limit=2)

    async def test_failure_cancels_items_still_running(self):
        """Once one item fails, slow items still in flight are cancelled."""
        cancelled = []

        async def work(n):
            if n == 0:
                raise RuntimeError("boom")
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.append(n)
                raise

        with pytest.raises(RuntimeError):
            await _run_bounded([0, 1, 2], work, limit=3)
        assert sorted(cancelled) == [1, 2]

    async def test_empty_list(self):
        """No items, no work, empty result."""
        async def work(_n):
            raise AssertionError("should not run")

        assert await _run_bounded([], work, limit=3) == []


class TestStepConcurrencySetting:
    """ACCOMMODATIONS_CONCURRENCY parsing."""

    def test_default_when_unset(self, monkeypatch):
        """Unset means the default."""
        monkeypatch.delenv("ACCOMMODATIONS_CONCURRENCY", raising=False)
        assert _step_concurrency() == DEFAULT_STEP_CONCURRENCY

    def test_reads_a_positive_number(self, monkeypatch):
        """A positive whole number is used as-is (1 = one course at a time)."""
        monkeypatch.setenv("ACCOMMODATIONS_CONCURRENCY", "1")
        assert _step_concurrency() == 1

    @pytest.mark.parametrize("raw", ["", "abc", "0", "-3", "2.5"])
    def test_bad_values_fall_back(self, monkeypatch, raw):
        """Blank, non-numeric and non-positive values fall back to the default."""
        monkeypatch.setenv("ACCOMMODATIONS_CONCURRENCY", raw)
        assert _step_concurrency() == DEFAULT_STEP_CONCURRENCY

    def test_default_is_modest(self):
        """Kept small: each step already runs its own quizzes concurrently."""
        assert 1 < orchestration.DEFAULT_STEP_CONCURRENCY <= 10
