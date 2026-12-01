"""
Tool-local settings for gk_student_activity.

Adds one tool-scoped env var beyond the shared Settings base:

    GK_ACTIVITY_SEARCH_TERM     SIS-course-id substring that marks a GK
                                 Chesterton dual-enrollment section
                                 (default "-GK"). Matched locally, never
                                 passed to Canvas as a search filter (see
                                 service.fetch_courses).
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_SEARCH_TERM = "-GK"


class GkActivitySettings(Settings):
    """Shared Canvas settings plus this tool's GK_ACTIVITY_SEARCH_TERM env var, read fresh on each access."""

    @property
    def search_term(self) -> str:
        """SIS-course-id substring that marks a GK section. Falls back to '-GK' when unset."""
        raw = os.environ.get("GK_ACTIVITY_SEARCH_TERM")
        return raw.strip() if raw and raw.strip() else DEFAULT_SEARCH_TERM


settings = GkActivitySettings()
