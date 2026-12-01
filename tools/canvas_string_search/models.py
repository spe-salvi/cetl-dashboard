"""Domain models for canvas_string_search: the search mode enum and one matched-item row."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class SearchType(str, Enum):
    """Which search to run: one user-supplied string, or the built-in library-link fragments."""

    STRING = "string"
    LIBRARY = "library"


@dataclass(slots=True)
class MatchRow:
    """One item (assignment, page, discussion, etc.) containing a match."""

    course_sis_id: str
    course_id: int
    item_name: str
    item_type: str
    item_url: str
    search_term: str
    string_in: str
    num_appears: int

    def to_row(self) -> dict:
        """Return the row as a plain dict, the shape stored in the job result and served by /rows."""
        return {
            "course_sis_id": self.course_sis_id,
            "course_id": self.course_id,
            "item_name": self.item_name,
            "item_type": self.item_type,
            "item_url": self.item_url,
            "search_term": self.search_term,
            "string_in": self.string_in,
            "num_appears": self.num_appears,
        }
