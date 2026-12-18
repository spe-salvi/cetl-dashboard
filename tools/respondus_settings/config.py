"""
Tool-local settings for respondus_settings.

The update copies missing guides and practice quizzes from one source
course: CETL's "E-Learning File Sharing" course (SND-Elearning, id 1411),
whose "Respondus Lockdown Browser" module holds all six standard items.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_SOURCE_COURSE_ID = 1411


def _number(key: str, default: float) -> float:
    """A positive number from the environment, or `default` when unset or not a positive number."""
    raw = os.environ.get(key)
    try:
        value = float(raw) if raw else default
    except ValueError:
        return default
    return value if value > 0 else default


class RespondusSettings(Settings):
    """Shared settings plus the update's source course and copy-wait knobs."""

    @property
    def respondus_source_course_id(self) -> int:
        """The course the update copies items from (RESPONDUS_SOURCE_COURSE_ID, default 1411)."""
        return int(_number("RESPONDUS_SOURCE_COURSE_ID", DEFAULT_SOURCE_COURSE_ID))

    @property
    def copy_poll_seconds(self) -> float:
        """Seconds between checks on a practice-quiz copy (RESPONDUS_COPY_POLL_SECONDS, default 3)."""
        return _number("RESPONDUS_COPY_POLL_SECONDS", 3.0)

    @property
    def copy_timeout_seconds(self) -> float:
        """How long to wait for one course's practice-quiz copy (RESPONDUS_COPY_TIMEOUT_SECONDS, default 600)."""
        return _number("RESPONDUS_COPY_TIMEOUT_SECONDS", 600.0)


settings = RespondusSettings()
