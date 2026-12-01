"""
Tool-local settings for ol_student_activity.

The reference tool used a bespoke USE_BETA (bool) + BASE_URL/BETA_URL pair
with a single shared token. This migration drops that in favor of the
shared CANVAS_ENV (test/beta/prod, separate tokens per tier) pattern
promoted into elearning_shared.config during publish_courses, so every
tool in the dashboard selects its Canvas environment the same way.

Adds two tool-scoped env vars beyond the shared Settings base:

    OL_ACTIVITY_SEARCH_TERM     SIS-course-id substring that marks a
                                 section as "online" (default "-OL-").
                                 NOT passed to Canvas as a search filter —
                                 see service.py's course-fetching docstring
                                 for why (a real Canvas pagination bug at
                                 this institution, also fixed at the shared
                                 CanvasClient level during this migration).
    OL_ACTIVITY_FAILING_THRESHOLD  Score below which a student is flagged
                                    "failing" in the report (default 60.0).
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_SEARCH_TERM = "-OL-"
DEFAULT_FAILING_THRESHOLD = 60.0


class OlActivitySettings(Settings):
    """Shared Canvas settings plus this tool's two OL_ACTIVITY_* env vars, read fresh on each access."""

    @property
    def search_term(self) -> str:
        """SIS-course-id substring that marks a section as online. Falls back to '-OL-' when unset."""
        raw = os.environ.get("OL_ACTIVITY_SEARCH_TERM")
        return raw.strip() if raw and raw.strip() else DEFAULT_SEARCH_TERM

    @property
    def failing_threshold(self) -> float:
        """Score strictly below which (and strictly above 0) a student is flagged failing. Falls back to 60.0 when unset."""
        raw = os.environ.get("OL_ACTIVITY_FAILING_THRESHOLD")
        if not raw or not raw.strip():
            return DEFAULT_FAILING_THRESHOLD
        try:
            return float(raw)
        except ValueError:
            return DEFAULT_FAILING_THRESHOLD


settings = OlActivitySettings()
