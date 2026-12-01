"""
Test-session setup for the whole repo.

The test suite must behave the same on any developer laptop or fresh
checkout, and must never pick up real credentials or real data folders. So
the developer's ``.env`` is NOT loaded during a normal test run: this file
points ``CETL_ENV_FILE`` (read by ``elearning_shared.config`` at import) at
an empty device before any test module imports the shared package.

The one exception is ``pytest -m integration``: those opt-in live-Canvas
checks need real credentials, so the real ``.env`` is loaded for them.
"""

from __future__ import annotations

import os
from pathlib import Path

# Runs at import, before any test module imports elearning_shared.config.
_REAL_ENV_FILE = os.environ.get("CETL_ENV_FILE") or str(Path(__file__).parent / ".env")
os.environ["CETL_ENV_FILE"] = os.devnull
# Tests use their own fakes; demo mode (DEMO_MODE=1) must never leak in.
os.environ.pop("DEMO_MODE", None)


def pytest_configure(config):
    """Load the real .env only when the live-Canvas integration tests were asked for."""
    markexpr = (config.option.markexpr or "").strip()
    if "integration" in markexpr and "not integration" not in markexpr:
        from dotenv import load_dotenv

        load_dotenv(_REAL_ENV_FILE)
