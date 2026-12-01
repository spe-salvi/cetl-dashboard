"""
Unit tests for delete_inactive.service.

Covers the ported regex/filtering helpers, cutoff parsing, and the
DeleteInactiveService methods against a mocked shared CanvasClient
(httpx.MockTransport) — including which courses each term key does and
does not pull in, since that decides whose enrollments can be deleted.
"""

from __future__ import annotations

from datetime import timezone

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.delete_inactive.exceptions import CutoffParseError, UnknownTermKeyError
from tools.delete_inactive.service import (
    CUTOFF_LOCAL_TZ,
    DeleteInactiveService,
    _course_number_in_range,
    _extract_course_number,
    _extract_prefix,
    _is_gt_subsession,
    parse_cutoff,
    resolve_term,
)
from tools.delete_inactive.term_config import TERM_DEFINITIONS, TermDefinition

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _client_with_handler(handler) -> CanvasClient:
    """A shared CanvasClient whose HTTP calls are answered by ``handler``."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _courses_handler(courses):
    """Handler that answers every request with the same course list."""
    def handler(request):
        """Return the canned course list."""
        return httpx.Response(200, json=courses)
    return handler


async def _ids_for(term_def, courses) -> set[int]:
    """Run get_courses_for_term over a canned course list and return the kept course ids."""
    svc = DeleteInactiveService(_client_with_handler(_courses_handler(courses)), account_id=1)
    return {c["id"] for c in await svc.get_courses_for_term(term_def)}


# ---------------------------------------------------------------------------
# Regex helpers — ported unchanged from the reference
# ---------------------------------------------------------------------------

class TestExtractCourseNumber:
    def test_standard_id(self):
        """The 3-digit number after the department code is extracted."""
        assert _extract_course_number("202650-HST-105-OL-1A") == 105

    def test_prefixed_id(self):
        """A prefix between the term code and first hyphen doesn't break extraction."""
        assert _extract_course_number("202650GM-CAT-800-A-DM") == 800

    def test_four_digit_number(self):
        """Four-digit course numbers are supported."""
        assert _extract_course_number("202650-THE-1001-A") == 1001

    def test_lowercase_id(self):
        """Matching is case-insensitive."""
        assert _extract_course_number("202650gm-cat-800-a") == 800

    def test_unparseable_returns_none(self):
        """An ID that doesn't follow the SIS pattern returns None."""
        assert _extract_course_number("not-a-sis-id") is None

    def test_none_input(self):
        """None returns None."""
        assert _extract_course_number(None) is None

    def test_empty_string(self):
        """An empty string returns None."""
        assert _extract_course_number("") is None


class TestExtractPrefix:
    def test_with_prefix(self):
        """Characters between the 6-digit term and the first hyphen are the prefix."""
        assert _extract_prefix("202530GT-THE-631-OL-A") == "GT"

    def test_no_prefix(self):
        """A plain term code has an empty prefix."""
        assert _extract_prefix("202530-THE-101-A") == ""

    def test_lowercase_prefix_is_uppercased(self):
        """Prefixes are normalized to upper case for comparison."""
        assert _extract_prefix("202530gt-THE-631-A") == "GT"

    def test_none_input(self):
        """None returns an empty prefix."""
        assert _extract_prefix(None) == ""

    def test_unparseable_returns_empty(self):
        """An ID without a 6-digit term code has no prefix."""
        assert _extract_prefix("ORG-CLUB") == ""


class TestIsGtSubsession:
    def test_gt_t1_is_subsession(self):
        """GT with -T1- is a GT sub-session course."""
        assert _is_gt_subsession("202530GT-THE-519-T1-A") is True

    def test_gt_t2_is_subsession(self):
        """GT with -T2- is a GT sub-session course."""
        assert _is_gt_subsession("202530GT-THE-519-T2-A") is True

    def test_gt_without_subsession_marker(self):
        """GT without a T1/T2 marker is not a sub-session course."""
        assert _is_gt_subsession("202530GT-THE-519-A") is False

    def test_non_gt_prefix(self):
        """A T1 marker on a non-GT prefix doesn't count."""
        assert _is_gt_subsession("202530B1-THE-519-T1-A") is False

    def test_none_input(self):
        """None is not a sub-session course."""
        assert _is_gt_subsession(None) is False


class TestCourseNumberInRange:
    def test_within_range(self):
        """A number inside the bounds is in range."""
        assert _course_number_in_range("202650-HST-450-A", 400, 499) is True

    def test_bounds_are_inclusive(self):
        """Both the min and max bounds themselves are in range."""
        assert _course_number_in_range("202650-HST-400-A", 400, 499) is True
        assert _course_number_in_range("202650-HST-499-A", 400, 499) is True

    def test_below_min(self):
        """A number below the minimum is out of range."""
        assert _course_number_in_range("202650-HST-105-A", 400, 499) is False

    def test_above_max(self):
        """A number above the maximum is out of range."""
        assert _course_number_in_range("202650-HST-600-A", 400, 499) is False

    def test_unbounded(self):
        """With no bounds, any parseable number is in range."""
        assert _course_number_in_range("202650-HST-105-A", None, None) is True

    def test_unparseable_excluded(self):
        """An unparseable ID is excluded so it can't land in the wrong bucket."""
        assert _course_number_in_range("garbage", 100, 200) is False

    def test_unparseable_excluded_even_when_unbounded(self):
        """Unparseable IDs are excluded even with no bounds set."""
        assert _course_number_in_range(None, None, None) is False


# ---------------------------------------------------------------------------
# parse_cutoff
# ---------------------------------------------------------------------------

class TestParseCutoff:
    def test_bare_date_assumed_local_tz(self):
        """A bare date means local midnight, returned as UTC."""
        dt = parse_cutoff("2026-05-12")
        local_midnight = dt.astimezone(CUTOFF_LOCAL_TZ)
        assert (local_midnight.hour, local_midnight.minute) == (0, 0)
        assert dt.tzinfo == timezone.utc

    def test_bare_date_in_summer_is_edt(self):
        """In daylight time, local midnight is 04:00 UTC."""
        assert parse_cutoff("2026-07-01").hour == 4

    def test_bare_date_in_winter_is_est(self):
        """In standard time, local midnight is 05:00 UTC."""
        assert parse_cutoff("2026-01-15").hour == 5

    def test_bare_datetime_assumed_local_tz(self):
        """A bare datetime is read as local time."""
        dt = parse_cutoff("2026-05-12T17:00:00")
        local = dt.astimezone(CUTOFF_LOCAL_TZ)
        assert local.hour == 17

    def test_explicit_offset_used_as_is(self):
        """An explicit offset wins over the local-timezone assumption."""
        dt = parse_cutoff("2026-05-12T17:00:00-04:00")
        assert dt.hour == 21

    def test_zulu_suffix(self):
        """A trailing Z means UTC."""
        dt = parse_cutoff("2026-05-12T21:00:00Z")
        assert dt.hour == 21
        assert dt.tzinfo == timezone.utc

    def test_surrounding_whitespace_is_ignored(self):
        """Leading/trailing spaces from a pasted value are stripped."""
        assert parse_cutoff("  2026-05-12T21:00:00Z \n") == parse_cutoff("2026-05-12T21:00:00Z")

    @pytest.mark.parametrize("raw", ["not-a-date", "", "   ", "05/12/2026", "2026-13-01"])
    def test_invalid_input_raises(self, raw):
        """Anything that isn't ISO 8601 raises CutoffParseError with a format hint."""
        with pytest.raises(CutoffParseError, match="ISO 8601"):
            parse_cutoff(raw)


# ---------------------------------------------------------------------------
# resolve_term
# ---------------------------------------------------------------------------

class TestResolveTerm:
    def test_known_key(self):
        """A configured key returns its TermDefinition."""
        td = resolve_term("orgs")
        assert td.sub_account_id == 204

    @pytest.mark.parametrize("key", list(TERM_DEFINITIONS))
    def test_every_configured_key_resolves(self, key):
        """Every key listed by GET /terms resolves."""
        assert resolve_term(key) is TERM_DEFINITIONS[key]

    def test_unknown_key_raises_with_available_keys_listed(self):
        """An unknown key raises, naming the valid keys."""
        with pytest.raises(UnknownTermKeyError) as exc_info:
            resolve_term("not-a-real-term")
        assert "orgs" in str(exc_info.value)

    def test_key_lookup_is_case_sensitive(self):
        """Keys must match exactly — 'ORGS' is not 'orgs'."""
        with pytest.raises(UnknownTermKeyError):
            resolve_term("ORGS")


# ---------------------------------------------------------------------------
# DeleteInactiveService — Canvas calls
# ---------------------------------------------------------------------------

class TestGetInactiveEnrollments:
    async def test_sends_bracket_param_as_plain_dict(self):
        """state[]=inactive goes out as a normal query param, no path workaround needed."""
        seen = {}

        def handler(request):
            """Record the query and return one enrollment."""
            seen["query"] = str(request.url.params)
            return httpx.Response(200, json=[
                {"id": 1, "user_id": 5, "course_id": 100, "sis_course_id": "X",
                 "sis_section_id": "SEC1", "sis_user_id": "S1",
                 "enrollment_state": "inactive", "type": "StudentEnrollment"},
            ])

        canvas = _client_with_handler(handler)
        svc = DeleteInactiveService(canvas, account_id=1)
        enrollments = await svc.get_inactive_enrollments(100)

        assert len(enrollments) == 1
        assert "state" in seen["query"] and "inactive" in seen["query"]

    async def test_hits_course_enrollments_path(self):
        """The request targets the given course's enrollments endpoint."""
        paths = []

        def handler(request):
            """Record the path and return no enrollments."""
            paths.append(request.url.path)
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        assert await svc.get_inactive_enrollments(321) == []
        assert paths == ["/api/v1/courses/321/enrollments"]

    async def test_follows_pagination(self):
        """Enrollments on a second page (signalled by a Link header) are included."""
        def handler(request):
            """Serve page 1 with a next link, then page 2 without."""
            if request.url.params.get("page") == "1":
                return httpx.Response(
                    200, json=[{"id": 1}],
                    headers={"Link": f'<{BASE_URL}/api/v1/courses/1/enrollments?page=2>; rel="next"'},
                )
            return httpx.Response(200, json=[{"id": 2}])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        assert [e["id"] for e in await svc.get_inactive_enrollments(1)] == [1, 2]

    async def test_canvas_403_raises_canvas_api_error(self):
        """A permissions error from Canvas surfaces as CanvasApiError (not retried)."""
        svc = DeleteInactiveService(
            _client_with_handler(lambda r: httpx.Response(403, json={"errors": ["unauthorized"]})),
            account_id=1,
        )
        with pytest.raises(CanvasApiError) as exc_info:
            await svc.get_inactive_enrollments(1)
        assert exc_info.value.status_code == 403


class TestGetCoursesByAccount:
    async def test_excludes_courses_without_sis_id(self):
        """Sub-account courses with no SIS ID are dropped."""
        courses = [
            {"id": 1, "name": "Has SIS", "sis_course_id": "202650-ORG-100-A"},
            {"id": 2, "name": "No SIS", "sis_course_id": None},
            {"id": 3, "name": "Empty SIS", "sis_course_id": ""},
            {"id": 4, "name": "Missing key"},
        ]
        svc = DeleteInactiveService(_client_with_handler(_courses_handler(courses)), account_id=1)
        courses = await svc.get_courses_by_account(204)
        assert [c["id"] for c in courses] == [1]

    async def test_hits_requested_sub_account(self):
        """The request goes to the given sub-account, not the root account."""
        paths = []

        def handler(request):
            """Record the path and return no courses."""
            paths.append(request.url.path)
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        await svc.get_courses_by_account(204)
        assert paths == ["/api/v1/accounts/204/courses"]


class TestGetCoursesByTermRequest:
    async def test_sends_term_id_to_root_account(self):
        """A term-based fetch queries the root account filtered by the Canvas term id."""
        seen = []

        def handler(request):
            """Record path and params and return no courses."""
            seen.append((request.url.path, dict(request.url.params)))
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=7)
        await svc.get_courses_for_term(TermDefinition(label="T", canvas_term_id=118))
        path, params = seen[0]
        assert path == "/api/v1/accounts/7/courses"
        assert params["enrollment_term_id"] == "118"
        assert "search_term" not in params

    async def test_search_term_is_passed_to_canvas(self):
        """A definition's search_term is forwarded to Canvas."""
        seen = []

        def handler(request):
            """Record params and return no courses."""
            seen.append(dict(request.url.params))
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        await svc.get_courses_for_term(TermDefinition(label="T", canvas_term_id=1, search_term="HST"))
        assert seen[0]["search_term"] == "HST"

    async def test_course_fetch_error_propagates(self):
        """A Canvas error while listing courses is raised, not swallowed into an empty list."""
        svc = DeleteInactiveService(
            _client_with_handler(lambda r: httpx.Response(401, json={})), account_id=1,
        )
        with pytest.raises(CanvasApiError):
            await svc.get_courses_for_term(resolve_term("fall-main"))


class TestGetCoursesForTerm:
    async def test_dispatches_to_sub_account_fetch(self):
        """'orgs' reads from the org sub-account."""
        def handler(request):
            """Assert the sub-account path and return one course."""
            assert "/accounts/204/courses" in str(request.url)
            return httpx.Response(200, json=[{"id": 1, "name": "Org Course", "sis_course_id": "X"}])

        canvas = _client_with_handler(handler)
        svc = DeleteInactiveService(canvas, account_id=1)
        courses = await svc.get_courses_for_term(resolve_term("orgs"))
        assert len(courses) == 1

    async def test_prefix_filter_excludes_gt_subsession_from_grad_online_1(self):
        """summer-grad-online-1 keeps plain GT courses but not GT-T1/T2 sub-session ones."""
        ids = await _ids_for(resolve_term("summer-grad-online-1"), [
            {"id": 1, "name": "GT plain", "sis_course_id": "202530GT-THE-519-A"},
            {"id": 2, "name": "GT subsession", "sis_course_id": "202530GT-THE-519-T1-A"},
        ])
        assert ids == {1}

    async def test_include_prefixes_drops_other_prefixes_and_no_prefix(self):
        """With only include_prefixes set, unlisted prefixes and no-prefix courses are dropped."""
        ids = await _ids_for(resolve_term("fall-gaming"), [
            {"id": 1, "name": "Gaming", "sis_course_id": "202650GA-THE-101-A"},
            {"id": 2, "name": "B2", "sis_course_id": "202650B2-THE-101-A"},
            {"id": 3, "name": "Main", "sis_course_id": "202650-THE-101-A"},
            {"id": 4, "name": "No SIS", "sis_course_id": None},
        ])
        assert ids == {1}

    async def test_no_prefix_must_contain_filter(self):
        """fall-ol2 keeps B2 courses and no-prefix -OL-2 courses only."""
        ids = await _ids_for(resolve_term("fall-ol2"), [
            {"id": 1, "name": "OL2 no prefix", "sis_course_id": "202650-THE-101-OL-2"},
            {"id": 2, "name": "Plain no prefix", "sis_course_id": "202650-THE-101-A"},
            {"id": 3, "name": "B2 prefix", "sis_course_id": "202650B2-THE-101-A"},
        ])
        assert ids == {1, 3}

    async def test_no_prefix_exclude_containing_filter(self):
        """summer-on-ground keeps listed prefixes and no-prefix courses except -OL-2 ones."""
        def handler(request):
            """Serve summer courses on the term fetch, nothing from the org sub-account."""
            if "/accounts/204/" in request.url.path:
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[
                {"id": 1, "name": "UL", "sis_course_id": "202650UL-THE-101-A"},
                {"id": 2, "name": "No prefix", "sis_course_id": "202650-THE-101-A"},
                {"id": 3, "name": "No prefix OL2", "sis_course_id": "202650-THE-101-OL-2"},
                {"id": 4, "name": "U2 (other sub-term)", "sis_course_id": "202650U2-THE-101-A"},
                {"id": 5, "name": "No SIS", "sis_course_id": None},
            ])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        ids = {c["id"] for c in await svc.get_courses_for_term(resolve_term("summer-on-ground"))}
        assert ids == {1, 2}

    async def test_gt_subsession_term_picks_matching_gt_courses(self):
        """summer-gt-1 keeps T1-prefix and GT-...-T1- courses, not GT plain or GT-T2."""
        ids = await _ids_for(resolve_term("summer-gt-1"), [
            {"id": 1, "name": "T1", "sis_course_id": "202650T1-THE-519-A"},
            {"id": 2, "name": "GT T1", "sis_course_id": "202650GT-THE-519-T1-A"},
            {"id": 3, "name": "GT T2", "sis_course_id": "202650GT-THE-519-T2-A"},
            {"id": 4, "name": "GT plain", "sis_course_id": "202650GT-THE-519-A"},
        ])
        assert ids == {1, 2}

    async def test_exclude_search_terms_matches_sis_id_or_name(self):
        """An exclusion substring in either the SIS ID or the name drops the course."""
        td = TermDefinition(label="T", canvas_term_id=1, exclude_search_terms=("-OL-2",))
        ids = await _ids_for(td, [
            {"id": 1, "name": "Keep", "sis_course_id": "202650-THE-101-A"},
            {"id": 2, "name": "Drop", "sis_course_id": "202650-THE-101-OL-2"},
            {"id": 3, "name": "Drop by name -OL-2", "sis_course_id": "202650-THE-102-A"},
            {"id": 4, "name": "Keep (no SIS)", "sis_course_id": None},
        ])
        assert ids == {1, 4}

    async def test_course_number_bounds_filter(self):
        """min/max course number keep only courses whose parsed number is in range."""
        td = TermDefinition(label="Grad", canvas_term_id=1, min_course_number=500)
        ids = await _ids_for(td, [
            {"id": 1, "name": "UG", "sis_course_id": "202650-THE-499-A"},
            {"id": 2, "name": "Grad", "sis_course_id": "202650-THE-500-A"},
            {"id": 3, "name": "Unparseable", "sis_course_id": "ODD-ID"},
        ])
        assert ids == {2}

    async def test_unfiltered_term_keeps_every_course(self):
        """A definition with no client-side filters keeps every course Canvas returns."""
        td = TermDefinition(label="T", canvas_term_id=1)
        ids = await _ids_for(td, [
            {"id": 1, "name": "A", "sis_course_id": "202650-THE-101-A"},
            {"id": 2, "name": "No SIS", "sis_course_id": None},
        ])
        assert ids == {1, 2}

    async def test_unicode_course_names_pass_through(self):
        """Non-ASCII course names don't trip the substring filters."""
        td = TermDefinition(label="T", canvas_term_id=1, exclude_search_terms=("-GA",))
        ids = await _ids_for(td, [{"id": 1, "name": "Théologie — Ñ", "sis_course_id": "202650-THE-101-A"}])
        assert ids == {1}

    async def test_empty_term_returns_empty_list(self):
        """A term with no courses yields an empty list."""
        assert await _ids_for(resolve_term("fall-gaming"), []) == set()

    async def test_include_orgs_appends_org_courses(self):
        """fall-main also pulls in courses from the org sub-account."""
        def handler(request):
            """Serve one main-campus course and one org course."""
            if "/accounts/1/courses" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "name": "Main", "sis_course_id": "202650-THE-101-A"}])
            return httpx.Response(200, json=[{"id": 2, "name": "Org", "sis_course_id": "202650-ORG-1-A"}])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        ids = {c["id"] for c in await svc.get_courses_for_term(resolve_term("fall-main"))}
        assert ids == {1, 2}

    async def test_include_orgs_still_drops_org_courses_without_sis_id(self):
        """Org courses appended by include_orgs are still subject to the SIS-ID requirement."""
        def handler(request):
            """Serve no main courses and one SIS-less org course."""
            if "/accounts/204/" in request.url.path:
                return httpx.Response(200, json=[{"id": 9, "name": "Org", "sis_course_id": None}])
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        assert await svc.get_courses_for_term(resolve_term("spring-main")) == []

    async def test_non_orgs_term_does_not_touch_org_sub_account(self):
        """A term without include_orgs never fetches the org sub-account."""
        paths = []

        def handler(request):
            """Record the path and return no courses."""
            paths.append(request.url.path)
            return httpx.Response(200, json=[])

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        await svc.get_courses_for_term(resolve_term("fall-gaming"))
        assert all("/accounts/204/" not in p for p in paths)


class TestDeleteEnrollment:
    async def test_sends_delete_with_task_param(self):
        """Deletion is an HTTP DELETE with task=delete on the enrollment's path."""
        seen = {}

        def handler(request):
            """Record method, path, and query."""
            seen["method"] = request.method
            seen["path"] = request.url.path
            seen["query"] = str(request.url.params)
            return httpx.Response(200, json={})

        svc = DeleteInactiveService(_client_with_handler(handler), account_id=1)
        await svc.delete_enrollment(100, 5)
        assert seen["method"] == "DELETE"
        assert seen["path"] == "/api/v1/courses/100/enrollments/5"
        assert "task=delete" in seen["query"]

    async def test_canvas_404_raises(self):
        """A rejected deletion raises CanvasApiError so the orchestrator can mark it FAILED."""
        svc = DeleteInactiveService(
            _client_with_handler(lambda r: httpx.Response(404, json={"errors": ["not found"]})),
            account_id=1,
        )
        with pytest.raises(CanvasApiError):
            await svc.delete_enrollment(100, 5)
