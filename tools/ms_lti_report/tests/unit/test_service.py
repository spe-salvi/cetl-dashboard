"""Unit tests for ms_lti_report's OneNote/Office detection logic."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from elearning_shared.exceptions import CanvasApiError
from tools.ms_lti_report.service import (
    _check_assignments,
    _check_items,
    _check_tabs,
    scan_course,
)


class TestCheckTabs:
    def test_onenote_label_detected(self):
        """A public "Class Notebook" tab counts as a OneNote tab."""
        assert _check_tabs([{"visibility": "public", "label": "Class Notebook"}]) == {"OneNote Tab"}

    def test_onenote_substring_detected(self):
        """A public tab labelled "OneNote" counts as a OneNote tab."""
        assert _check_tabs([{"visibility": "public", "label": "OneNote"}]) == {"OneNote Tab"}

    def test_office365_label_detected(self):
        """A public "Office 365" tab counts as an Office tab."""
        assert _check_tabs([{"visibility": "public", "label": "Office 365"}]) == {"Office Tab"}

    def test_label_match_is_case_insensitive(self):
        """Label matching ignores case."""
        assert _check_tabs([{"visibility": "public", "label": "ONENOTE CLASS NOTEBOOK"}]) == {"OneNote Tab"}

    def test_one_tab_can_match_both_types(self):
        """A label mentioning both OneNote and Office 365 yields both types."""
        tabs = [{"visibility": "public", "label": "Office 365 OneNote"}]
        assert _check_tabs(tabs) == {"OneNote Tab", "Office Tab"}

    def test_office_without_365_not_detected(self):
        """A tab must say "office 365", not just "office", to count."""
        assert _check_tabs([{"visibility": "public", "label": "Office Hours"}]) == set()

    def test_non_public_tab_excluded(self):
        """Tabs hidden from students are ignored."""
        assert _check_tabs([{"visibility": "admins", "label": "OneNote"}]) == set()

    def test_tab_missing_visibility_excluded(self):
        """A tab with no visibility field is treated as not public."""
        assert _check_tabs([{"label": "OneNote"}]) == set()

    def test_null_label_ignored(self):
        """A public tab whose label is null doesn't crash and matches nothing."""
        assert _check_tabs([{"visibility": "public", "label": None}]) == set()

    def test_duplicate_tabs_reported_once(self):
        """Two OneNote tabs in one course produce a single type."""
        tabs = [
            {"visibility": "public", "label": "OneNote"},
            {"visibility": "public", "label": "Class Notebook"},
        ]
        assert _check_tabs(tabs) == {"OneNote Tab"}

    def test_unrelated_tab_excluded(self):
        """An ordinary course tab matches nothing."""
        assert _check_tabs([{"visibility": "public", "label": "Grades"}]) == set()

    def test_empty_list(self):
        """No tabs means no types."""
        assert _check_tabs([]) == set()

    def test_none(self):
        """A None tab list is treated as empty."""
        assert _check_tabs(None) == set()


class TestCheckItems:
    def test_onenote_item_detected(self):
        """An external-tool item with "onenote" in its URL counts as a OneNote item."""
        items = [{"type": "ExternalTool", "external_url": "https://onenote.example.com/x"}]
        assert _check_items(items) == {"OneNote Item"}

    def test_office_item_detected(self):
        """An external-tool item with "office" in its URL counts as an Office item."""
        items = [{"type": "ExternalTool", "external_url": "https://office.example.com/x"}]
        assert _check_items(items) == {"Office Item"}

    def test_url_matching_both_yields_both_types(self):
        """A OneNote URL hosted on an office domain yields both item types."""
        items = [{"type": "ExternalTool", "external_url": "https://www.onenote.office.com/lti"}]
        assert _check_items(items) == {"OneNote Item", "Office Item"}

    def test_url_match_is_case_insensitive(self):
        """URL matching ignores case."""
        items = [{"type": "ExternalTool", "external_url": "https://OneNote.Example.com"}]
        assert _check_items(items) == {"OneNote Item"}

    def test_missing_external_url_ignored(self):
        """An external-tool item with no or null URL doesn't crash and matches nothing."""
        items = [{"type": "ExternalTool"}, {"type": "ExternalTool", "external_url": None}]
        assert _check_items(items) == set()

    def test_non_external_tool_excluded(self):
        """Only ExternalTool items are checked, whatever their URL."""
        items = [{"type": "Assignment", "external_url": "https://onenote.example.com"}]
        assert _check_items(items) == set()

    def test_empty(self):
        """No items means no types."""
        assert _check_items([]) == set()

    def test_none(self):
        """A None item list is treated as empty."""
        # The shared CanvasClient's get_paginated_json already unwraps a
        # single-key {"items": [...]}-shaped dict response before this
        # function ever sees it, so it only ever receives a list or None.
        assert _check_items(None) == set()


class TestCheckAssignments:
    def test_onenote_assignment_detected(self):
        """An external-tool assignment launching a OneNote URL counts."""
        a = [{
            "submission_types": ["external_tool"],
            "external_tool_tag_attributes": {"url": "https://onenote.example.com/launch"},
        }]
        assert _check_assignments(a) == {"OneNote Assignment"}

    def test_office365_assignment_detected(self):
        """An external-tool assignment launching an office365 URL counts."""
        a = [{
            "submission_types": ["external_tool"],
            "external_tool_tag_attributes": {"url": "https://office365.example.com/launch"},
        }]
        assert _check_assignments(a) == {"Office Assignment"}

    def test_plain_office_url_not_detected(self):
        """Assignments need "office365" in the URL; plain "office" doesn't count."""
        a = [{
            "submission_types": ["external_tool"],
            "external_tool_tag_attributes": {"url": "https://office.example.com/launch"},
        }]
        assert _check_assignments(a) == set()

    def test_non_external_tool_excluded(self):
        """Assignments not submitted through an external tool are ignored."""
        a = [{
            "submission_types": ["online_upload"],
            "external_tool_tag_attributes": {"url": "https://onenote.example.com"},
        }]
        assert _check_assignments(a) == set()

    def test_null_url_does_not_crash(self):
        """Regression: Canvas can send ``"url": null``; that must match nothing, not raise."""
        a = [{"submission_types": ["external_tool"], "external_tool_tag_attributes": {"url": None}}]
        assert _check_assignments(a) == set()

    def test_missing_tag_attributes_ignored(self):
        """An external-tool assignment with no or null tag attributes matches nothing."""
        a = [
            {"submission_types": ["external_tool"]},
            {"submission_types": ["external_tool"], "external_tool_tag_attributes": None},
        ]
        assert _check_assignments(a) == set()

    def test_null_submission_types_ignored(self):
        """An assignment with null submission_types is skipped without error."""
        assert _check_assignments([{"submission_types": None}]) == set()

    def test_empty(self):
        """No assignments means no types."""
        assert _check_assignments([]) == set()

    def test_none(self):
        """A None assignment list is treated as empty."""
        assert _check_assignments(None) == set()


def _mock_canvas(*, tabs=None, modules=None, items_by_module=None, assignments=None):
    """Build a fake CanvasClient that answers the per-course tabs/modules/items/assignments paths."""
    canvas = AsyncMock()

    async def get_paginated_json(path, params=None):
        """Route each requested Canvas path to the canned data given above."""
        if path.endswith("/tabs"):
            return tabs or []
        if path.endswith("/modules"):
            return modules or []
        if "/modules/" in path and path.endswith("/items"):
            module_id = int(path.split("/")[-2])
            return (items_by_module or {}).get(module_id, [])
        if path.endswith("/assignments"):
            return assignments or []
        raise AssertionError(f"unexpected path: {path}")

    canvas.get_paginated_json.side_effect = get_paginated_json
    return canvas


class TestScanCourse:
    async def test_combines_all_three_surfaces(self):
        """Types from tabs, module items and assignments are merged into one row each."""
        canvas = _mock_canvas(
            tabs=[{"visibility": "public", "label": "Office 365"}],
            modules=[{"id": 1}],
            items_by_module={1: [{"type": "ExternalTool", "external_url": "https://onenote.x/y"}]},
            assignments=[{
                "submission_types": ["external_tool"],
                "external_tool_tag_attributes": {"url": "https://office365.x/y"},
            }],
        )
        course = {"id": 500, "sis_course_id": "THE-101-OL-A"}
        rows = await scan_course(canvas, course)

        type_names = {r["type_name"] for r in rows}
        assert type_names == {"Office Tab", "OneNote Item", "Office Assignment"}
        assert all(r["course_id"] == "THE-101-OL-A" for r in rows)

    async def test_rows_sorted_by_type_name(self):
        """Rows for one course come back in alphabetical type order."""
        canvas = _mock_canvas(
            tabs=[{"visibility": "public", "label": "Office 365 OneNote"}],
            assignments=[{
                "submission_types": ["external_tool"],
                "external_tool_tag_attributes": {"url": "https://onenote.x"},
            }],
        )
        rows = await scan_course(canvas, {"id": 1, "sis_course_id": "X"})
        assert [r["type_name"] for r in rows] == ["Office Tab", "OneNote Assignment", "OneNote Tab"]

    async def test_course_without_sis_id_reports_none(self):
        """A course with no SIS ID still produces rows, with course_id None."""
        canvas = _mock_canvas(tabs=[{"visibility": "public", "label": "OneNote"}])
        rows = await scan_course(canvas, {"id": 7})
        assert rows == [{"course_id": None, "type_name": "OneNote Tab"}]

    async def test_no_matches_returns_empty(self):
        """A course with nothing Microsoft-related returns no rows."""
        canvas = _mock_canvas()
        course = {"id": 501, "sis_course_id": "PHI-201"}
        rows = await scan_course(canvas, course)
        assert rows == []

    async def test_multiple_modules_checked(self):
        """Items from every module are checked, not just the first."""
        canvas = _mock_canvas(
            modules=[{"id": 1}, {"id": 2}],
            items_by_module={
                1: [{"type": "ExternalTool", "external_url": "https://onenote.x"}],
                2: [{"type": "ExternalTool", "external_url": "https://office.x"}],
            },
        )
        course = {"id": 502, "sis_course_id": "ENG-100"}
        rows = await scan_course(canvas, course)
        type_names = {r["type_name"] for r in rows}
        assert type_names == {"OneNote Item", "Office Item"}

    async def test_module_without_id_skipped(self):
        """A module missing its id is skipped instead of requesting a bogus items URL."""
        canvas = _mock_canvas(modules=[{"name": "broken"}])
        assert await scan_course(canvas, {"id": 1, "sis_course_id": "X"}) == []
        paths = [c.args[0] for c in canvas.get_paginated_json.await_args_list]
        assert not any(p.endswith("/items") for p in paths)

    async def test_requests_use_canvas_course_id(self):
        """The Canvas numeric id (not the SIS id) is used in each request path."""
        canvas = _mock_canvas(modules=[{"id": 9}])
        await scan_course(canvas, {"id": 42, "sis_course_id": "SIS-42"})
        paths = {c.args[0] for c in canvas.get_paginated_json.await_args_list}
        assert paths == {
            "/api/v1/courses/42/tabs",
            "/api/v1/courses/42/modules",
            "/api/v1/courses/42/modules/9/items",
            "/api/v1/courses/42/assignments",
        }

    async def test_canvas_error_propagates(self):
        """A Canvas error on any surface is raised to the caller, which decides how to report it."""
        canvas = _mock_canvas()
        real = canvas.get_paginated_json.side_effect

        async def failing(path, params=None):
            """Fail the assignments call with a 403; answer everything else normally."""
            if path.endswith("/assignments"):
                raise CanvasApiError("Forbidden", status_code=403)
            return await real(path, params)

        canvas.get_paginated_json.side_effect = failing
        with pytest.raises(CanvasApiError):
            await scan_course(canvas, {"id": 1, "sis_course_id": "X"})
