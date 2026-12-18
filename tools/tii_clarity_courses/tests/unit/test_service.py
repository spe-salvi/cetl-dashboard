"""Unit tests for tii_clarity_courses's Clarity assignment matching logic."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest

from elearning_shared.exceptions import CanvasApiError
from tools.tii_clarity_courses.service import (
    PER_PAGE,
    STANDARD_CLARITY_URL,
    WRITING_CLARITY_URL,
    fetch_and_filter,
)


BASE_URL = "https://canvas.example.edu"


def _assignment(id, url, name="Test Assignment", submission_types=None):
    """Build a Canvas assignment dict that launches the given external-tool URL."""
    return {
        "id": id,
        "name": name,
        "submission_types": submission_types if submission_types is not None else ["external_tool"],
        "external_tool_tag_attributes": {"url": url} if url is not None else None,
    }


def _mock_canvas(assignments):
    """A fake CanvasClient whose paginated fetch returns the given assignments."""
    canvas = AsyncMock()
    canvas.base_url = BASE_URL
    canvas.get_paginated_json.return_value = assignments
    return canvas


class TestFetchAndFilter:
    async def test_writing_clarity_detected(self):
        """An athena-launch assignment becomes one Writing Clarity row with SIS course id."""
        canvas = _mock_canvas([_assignment(1, WRITING_CLARITY_URL, "Writing Assignment")])
        course = {"id": 101, "sis_course_id": "THE-501-OL-1"}
        rows = await fetch_and_filter(canvas, course)
        assert len(rows) == 1
        assert rows[0]["clarity_type"] == "Writing Clarity"
        assert rows[0]["assignment_name"] == "Writing Assignment"
        assert rows[0]["course_id"] == "THE-501-OL-1"
        assert rows[0]["assignment_id"] == 1

    async def test_rows_link_to_course_and_assignment(self):
        """Each row carries Canvas links to its course and assignment, built from the client's base URL."""
        canvas = _mock_canvas([_assignment(7, WRITING_CLARITY_URL)])
        rows = await fetch_and_filter(canvas, {"id": 101, "sis_course_id": "THE-501-OL-1"})
        assert rows[0]["course_url"] == f"{BASE_URL}/courses/101"
        assert rows[0]["assignment_url"] == f"{BASE_URL}/courses/101/assignments/7"

    async def test_links_use_canvas_id_when_no_sis_id(self):
        """Links use the Canvas course id, so a course with no SIS ID still gets them."""
        canvas = _mock_canvas([_assignment(8, STANDARD_CLARITY_URL)])
        rows = await fetch_and_filter(canvas, {"id": 55, "sis_course_id": None})
        assert rows[0]["course_url"] == f"{BASE_URL}/courses/55"
        assert rows[0]["assignment_url"] == f"{BASE_URL}/courses/55/assignments/8"

    async def test_standard_clarity_detected(self):
        """An lfw-launch assignment is labelled Standard Clarity."""
        canvas = _mock_canvas([_assignment(2, STANDARD_CLARITY_URL)])
        course = {"id": 102, "sis_course_id": "BUS-601-OL-1"}
        rows = await fetch_and_filter(canvas, course)
        assert rows[0]["clarity_type"] == "Standard Clarity"

    async def test_non_clarity_assignment_excluded(self):
        """External-tool assignments for other LTI tools are ignored."""
        canvas = _mock_canvas([_assignment(3, "https://some-other-lti.com/launch")])
        course = {"id": 103, "sis_course_id": "PHI-201-OL-1"}
        rows = await fetch_and_filter(canvas, course)
        assert rows == []

    async def test_non_external_tool_excluded(self):
        """A Clarity URL on a non-external-tool assignment does not count."""
        canvas = _mock_canvas([
            _assignment(4, WRITING_CLARITY_URL, "Regular Assignment", submission_types=["online_upload"])
        ])
        course = {"id": 104, "sis_course_id": "THE-100"}
        rows = await fetch_and_filter(canvas, course)
        assert rows == []

    async def test_missing_external_tool_attrs_excluded(self):
        """A null external_tool_tag_attributes is treated as no URL, not a crash."""
        canvas = _mock_canvas([_assignment(5, None, "No Attrs")])
        course = {"id": 105, "sis_course_id": "ENG-200"}
        rows = await fetch_and_filter(canvas, course)
        assert rows == []

    async def test_multiple_assignments_mixed(self):
        """Only the Clarity assignments out of a mixed list are returned."""
        canvas = _mock_canvas([
            _assignment(10, WRITING_CLARITY_URL),
            _assignment(11, "https://other.com/lti"),
            _assignment(12, STANDARD_CLARITY_URL),
        ])
        course = {"id": 106, "sis_course_id": "THE-601"}
        rows = await fetch_and_filter(canvas, course)
        assert {r["assignment_id"] for r in rows} == {10, 12}

    async def test_calls_paginated_assignments_endpoint_with_per_page(self):
        """Assignments are listed from the course's endpoint at 100 per page."""
        canvas = _mock_canvas([])
        course = {"id": 200, "sis_course_id": "X-1"}
        await fetch_and_filter(canvas, course)
        canvas.get_paginated_json.assert_awaited_once_with(
            "/api/v1/courses/200/assignments", params={"per_page": PER_PAGE},
        )
        assert PER_PAGE == 100

    async def test_empty_assignment_list(self):
        """A course with no assignments yields no rows."""
        canvas = _mock_canvas([])
        course = {"id": 201, "sis_course_id": "X-2"}
        rows = await fetch_and_filter(canvas, course)
        assert rows == []

    async def test_null_submission_types_excluded(self):
        """Canvas sending submission_types: null is handled as an empty list."""
        assignment = _assignment(6, WRITING_CLARITY_URL)
        assignment["submission_types"] = None
        rows = await fetch_and_filter(_mock_canvas([assignment]), {"id": 1, "sis_course_id": "A"})
        assert rows == []

    async def test_external_tool_among_several_submission_types_matches(self):
        """external_tool only has to be one of the submission types."""
        assignment = _assignment(7, STANDARD_CLARITY_URL, submission_types=["online_upload", "external_tool"])
        rows = await fetch_and_filter(_mock_canvas([assignment]), {"id": 1, "sis_course_id": "A"})
        assert [r["assignment_id"] for r in rows] == [7]

    async def test_course_without_sis_id_reports_none(self):
        """A course with no SIS ID still yields rows, with course_id None."""
        rows = await fetch_and_filter(
            _mock_canvas([_assignment(8, WRITING_CLARITY_URL)]), {"id": 1, "sis_course_id": None},
        )
        assert rows[0]["course_id"] is None

    async def test_url_must_match_exactly(self):
        """A Clarity URL with extra query text is not treated as Clarity."""
        rows = await fetch_and_filter(
            _mock_canvas([_assignment(9, WRITING_CLARITY_URL + "?foo=1")]), {"id": 1, "sis_course_id": "A"},
        )
        assert rows == []

    async def test_unicode_assignment_name_preserved(self):
        """Non-ASCII assignment names pass through untouched."""
        rows = await fetch_and_filter(
            _mock_canvas([_assignment(10, WRITING_CLARITY_URL, "Ensayo — Teología ✝")]),
            {"id": 1, "sis_course_id": "A"},
        )
        assert rows[0]["assignment_name"] == "Ensayo — Teología ✝"

    async def test_canvas_error_propagates(self):
        """A Canvas error is left for the orchestrator to record as a failed course."""
        canvas = AsyncMock()
        canvas.get_paginated_json.side_effect = CanvasApiError("Forbidden", status_code=403)
        with pytest.raises(CanvasApiError):
            await fetch_and_filter(canvas, {"id": 1, "sis_course_id": "A"})

    async def test_transport_error_propagates(self):
        """A network timeout after retries is also left for the orchestrator."""
        canvas = AsyncMock()
        canvas.get_paginated_json.side_effect = httpx.ReadTimeout("timed out")
        with pytest.raises(httpx.TransportError):
            await fetch_and_filter(canvas, {"id": 1, "sis_course_id": "A"})
