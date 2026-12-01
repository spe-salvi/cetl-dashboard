"""Unit tests for canvas_string_search domain models."""

from __future__ import annotations

from tools.canvas_string_search.models import MatchRow, SearchType
from tools.canvas_string_search.schemas import MatchRowResponse


def _row() -> MatchRow:
    """A representative matched-page row."""
    return MatchRow(
        course_sis_id="202610-PHL-212", course_id=42, item_name="Syllabus",
        item_type="Page", item_url="https://canvas.test/courses/42/pages/syllabus",
        search_term="ohiolink", string_in="Description", num_appears=2,
    )


def test_match_row_to_row_shape():
    """to_row returns the row's fields as a dict with the same values."""
    d = _row().to_row()
    assert d["course_sis_id"] == "202610-PHL-212"
    assert d["course_id"] == 42
    assert d["item_type"] == "Page"
    assert d["num_appears"] == 2


def test_match_row_to_row_matches_response_schema():
    """to_row has exactly the fields /rows serves, so every row validates as a response."""
    d = _row().to_row()
    assert set(d) == set(MatchRowResponse.model_fields)
    assert MatchRowResponse(**d).model_dump() == d


def test_search_type_values():
    """The enum values are the strings the API accepts for search_type."""
    assert SearchType.STRING.value == "string"
    assert SearchType.LIBRARY.value == "library"
