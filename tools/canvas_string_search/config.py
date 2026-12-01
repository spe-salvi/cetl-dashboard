"""
Tool-local settings for canvas_string_search.

Adds one env var beyond the shared Settings base: LIBRARY_SEARCH_STRINGS,
a comma-separated list of URL fragments searched together in "library"
mode. Defaults to the fragments the tool was originally built for (a
library eReserves/linked-resources migration), so an empty/unset env var
doesn't silently disable library mode.
"""

from __future__ import annotations

import os

from elearning_shared.config import Settings

DEFAULT_LIBRARY_SEARCH_STRINGS: tuple[str, ...] = (
    "ohiolink", "fr.opal", "proxy.opal", "cat.opal", "ebscohost",
)


class StringSearchSettings(Settings):
    """Shared Canvas settings plus this tool's library-link list."""

    @property
    def library_search_strings(self) -> list[str]:
        """
        The URL fragments searched together in "library" mode.

        Reads LIBRARY_SEARCH_STRINGS as a comma-separated list. Falls back
        to DEFAULT_LIBRARY_SEARCH_STRINGS when unset — an empty env var is
        almost certainly a misconfiguration, not an intentional "search
        nothing," so it's treated the same as unset.
        """
        raw = os.environ.get("LIBRARY_SEARCH_STRINGS")
        if not raw or not raw.strip():
            return list(DEFAULT_LIBRARY_SEARCH_STRINGS)
        return [s.strip() for s in raw.split(",") if s.strip()]


settings = StringSearchSettings()
