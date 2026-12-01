"""
Unit tests for publish_courses service functions.

Covers the same four behaviors the empirical synthetic pass on the
reference script validated before migration — modality classification,
enrollment detection, apply_action_to_course's check ordering, and
dry_run's zero-API-call guarantee — plus term resolution and the new
Canvas write path, now exercised against the real (mocked) CanvasClient
instead of ad hoc synthetic calls.
"""

from __future__ import annotations

import re

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.publish_courses.exceptions import TermResolutionError
from tools.publish_courses.models import Action, Modality, OutcomeStatus
from tools.publish_courses.service import (
    PublishCoursesService,
    apply_action_to_course,
    classify_modality,
    course_matches_filter,
    has_enrollments,
)

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105

ONLINE_PATTERN = re.compile(r"-OL-")


def _client_with_handler(handler) -> CanvasClient:
    """Builds a CanvasClient whose HTTP calls all go to `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _service_with_handler(handler, account_id: int = 1) -> PublishCoursesService:
    """Builds a PublishCoursesService backed by a fake Canvas `handler`."""
    return PublishCoursesService(_client_with_handler(handler), account_id=account_id)


def _term(id=1, name="Fall 2026", start_at="2026-08-01T00:00:00Z"):
    """Makes a minimal Canvas enrollment-term dict for test responses."""
    return {"id": id, "name": name, "start_at": start_at}


# ---------------------------------------------------------------------------
# classify_modality
# ---------------------------------------------------------------------------

class TestClassifyModality:
    def test_matches_online_pattern(self):
        """An SIS id containing -OL- is classified as online."""
        assert classify_modality("202610-PHL-212-OL-C", ONLINE_PATTERN) == Modality.ONLINE

    def test_no_match_is_on_ground(self):
        """An SIS id without -OL- is classified as on-ground."""
        assert classify_modality("202610-PHL-212-A", ONLINE_PATTERN) == Modality.ON_GROUND

    def test_none_sis_id_is_on_ground(self):
        """A course with no SIS id counts as on-ground."""
        assert classify_modality(None, ONLINE_PATTERN) == Modality.ON_GROUND

    def test_empty_sis_id_is_on_ground(self):
        """An empty SIS id counts as on-ground."""
        assert classify_modality("", ONLINE_PATTERN) == Modality.ON_GROUND

    def test_pattern_matches_anywhere_not_just_prefix(self):
        """The online pattern can match in the middle of the SIS id."""
        assert classify_modality("prefix-OL-suffix", ONLINE_PATTERN) == Modality.ONLINE


class TestCourseMatchesFilter:
    def test_all_matches_everything(self):
        """The 'all' filter accepts both online and on-ground courses."""
        assert course_matches_filter(Modality.ONLINE, Modality.ALL) is True
        assert course_matches_filter(Modality.ON_GROUND, Modality.ALL) is True

    def test_exact_match_required_otherwise(self):
        """Any other filter only accepts courses of that exact modality."""
        assert course_matches_filter(Modality.ONLINE, Modality.ONLINE) is True
        assert course_matches_filter(Modality.ONLINE, Modality.ON_GROUND) is False


# ---------------------------------------------------------------------------
# has_enrollments
# ---------------------------------------------------------------------------

class TestHasEnrollments:
    def test_true_with_students(self):
        """A course with students counts as having enrollments."""
        assert has_enrollments({"total_students": 5, "teachers": []}) is True

    def test_true_with_teacher_only(self):
        """A course with only a teacher counts as having enrollments."""
        assert has_enrollments({"total_students": 0, "teachers": [{"id": 1}]}) is True

    def test_false_when_empty(self):
        """Zero students and no teachers means no enrollments."""
        assert has_enrollments({"total_students": 0, "teachers": []}) is False

    def test_false_when_keys_missing(self):
        """Missing enrollment fields are treated as no enrollments."""
        assert has_enrollments({}) is False

    def test_false_when_values_are_null(self):
        """Null enrollment fields are treated as no enrollments."""
        assert has_enrollments({"total_students": None, "teachers": None}) is False


class TestClassifyModalityCustomPattern:
    def test_custom_pattern_replaces_default(self):
        """A custom pattern replaces -OL- rather than adding to it."""
        pattern = re.compile(r"^ONL")
        assert classify_modality("ONL-PHL-212", pattern) == Modality.ONLINE
        assert classify_modality("202610-PHL-OL-1", pattern) == Modality.ON_GROUND

    def test_default_pattern_is_case_sensitive(self):
        """The default -OL- pattern does not match lowercase -ol-."""
        assert classify_modality("202610-phl-ol-1", ONLINE_PATTERN) == Modality.ON_GROUND


# ---------------------------------------------------------------------------
# apply_action_to_course — the safety-critical core
# ---------------------------------------------------------------------------

class TestApplyActionToCourse:
    async def test_already_in_target_state_skips_before_enrollment_check(self):
        """The 'already in target state' check wins over the empty-course check."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        canvas = _client_with_handler(handler)
        course = {
            "id": 1, "name": "Empty but Published", "sis_course_id": None,
            "workflow_state": "available", "total_students": 0, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SKIPPED
        assert outcome.detail == "already in target state"

    async def test_empty_course_skipped_on_publish(self):
        """Publishing a course with nobody enrolled is skipped."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        canvas = _client_with_handler(handler)
        course = {
            "id": 2, "name": "Empty", "sis_course_id": None,
            "workflow_state": "unpublished", "total_students": 0, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SKIPPED
        assert "no enrollments" in outcome.detail

    async def test_dry_run_makes_zero_api_calls(self):
        """A dry-run publish makes no Canvas calls and reports the offer event."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("dry_run must not call Canvas")

        canvas = _client_with_handler(handler)
        course = {
            "id": 3, "name": "Has Students", "sis_course_id": None,
            "workflow_state": "unpublished", "total_students": 5, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=True)
        assert outcome.status == OutcomeStatus.DRY_RUN
        assert "offer" in outcome.detail

    async def test_dry_run_unpublish_reports_claim_event(self):
        """A dry-run unpublish reports the claim event it would send."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("dry_run must not call Canvas")

        canvas = _client_with_handler(handler)
        course = {"id": 4, "name": "X", "sis_course_id": None, "workflow_state": "available"}
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=True)
        assert outcome.status == OutcomeStatus.DRY_RUN
        assert "claim" in outcome.detail

    async def test_real_publish_calls_canvas_with_offer_event(self):
        """A real publish sends PUT with course[event]=offer and is SUCCESS."""
        seen = {}

        def handler(request):
            """Fake Canvas that records the request and accepts it."""
            seen["method"] = request.method
            seen["body"] = request.read().decode()
            return httpx.Response(200, json={"id": 5, "workflow_state": "available"})

        canvas = _client_with_handler(handler)
        course = {
            "id": 5, "name": "Real", "sis_course_id": None,
            "workflow_state": "unpublished", "total_students": 3, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SUCCESS
        assert seen["method"] == "PUT"
        assert "course%5Bevent%5D=offer" in seen["body"]

    async def test_failed_unpublish_recorded_not_raised(self):
        """A Canvas rejection on unpublish becomes a FAILED outcome, not an exception."""
        # Canvas refuses "claim" (unpublish) once a course has student submissions.
        def handler(request):
            """Fake Canvas that rejects the write with a 400."""
            return httpx.Response(400, json={"errors": ["course has submissions"]})

        canvas = _client_with_handler(handler)
        course = {"id": 6, "name": "Locked", "sis_course_id": None, "workflow_state": "available"}
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.FAILED
        assert outcome.detail  # error message preserved

    async def test_unpublish_has_no_enrollment_guard(self):
        """Unpublishing an empty course is allowed (no enrollment guard)."""
        def handler(request):
            """Fake Canvas that accepts the write."""
            return httpx.Response(200, json={"id": 7})

        canvas = _client_with_handler(handler)
        course = {
            "id": 7, "name": "Empty", "sis_course_id": None,
            "workflow_state": "available", "total_students": 0, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SUCCESS

    async def test_real_unpublish_sends_claim_to_course_url(self):
        """A real unpublish sends course[event]=claim to /api/v1/courses/:id."""
        seen = {}

        def handler(request):
            """Fake Canvas that records the request path and body."""
            seen["path"] = request.url.path
            seen["body"] = request.read().decode()
            return httpx.Response(200, json={"id": 8})

        canvas = _client_with_handler(handler)
        course = {"id": 8, "name": "X", "sis_course_id": None, "workflow_state": "available"}
        await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert seen["path"] == "/api/v1/courses/8"
        assert "course%5Bevent%5D=claim" in seen["body"]

    async def test_unpublish_already_unpublished_is_skipped(self):
        """Unpublishing an already-unpublished course is skipped."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        canvas = _client_with_handler(handler)
        course = {"id": 9, "name": "X", "sis_course_id": None, "workflow_state": "unpublished"}
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SKIPPED
        assert outcome.detail == "already in target state"

    async def test_dry_run_still_skips_empty_course_on_publish(self):
        """A dry run still reports empty courses as SKIPPED, like a real run would."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        canvas = _client_with_handler(handler)
        course = {
            "id": 10, "name": "Empty", "sis_course_id": None,
            "workflow_state": "unpublished", "total_students": 0, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=True)
        assert outcome.status == OutcomeStatus.SKIPPED

    async def test_concluded_course_is_not_treated_as_published(self):
        """A concluded course is not treated as published, so it still gets the offer event."""
        def handler(request):
            """Fake Canvas that accepts the write."""
            return httpx.Response(200, json={"id": 11})

        canvas = _client_with_handler(handler)
        course = {
            "id": 11, "name": "Done", "sis_course_id": None,
            "workflow_state": "completed", "total_students": 2, "teachers": [],
        }
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.SUCCESS
        assert outcome.previous_state == "completed"

    async def test_missing_workflow_state_reported_as_unknown(self):
        """A course with no workflow_state is reported with previous state 'unknown'."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        canvas = _client_with_handler(handler)
        course = {"id": 12, "name": "X", "total_students": 1}
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=True)
        assert outcome.previous_state == "unknown"
        assert outcome.sis_course_id is None

    async def test_forbidden_recorded_as_failed_with_status_in_detail(self):
        """A 403 from Canvas marks the course FAILED without retrying."""
        calls = []

        def handler(request):
            """Fake Canvas that counts calls and returns 403."""
            calls.append(request)
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        canvas = _client_with_handler(handler)
        course = {"id": 13, "name": "X", "sis_course_id": "S1", "workflow_state": "unpublished",
                  "total_students": 1}
        outcome = await apply_action_to_course(canvas, course, action=Action.PUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.FAILED
        assert "403" in outcome.detail
        assert len(calls) == 1  # 4xx is not retried
        assert outcome.sis_course_id == "S1"

    async def test_server_error_after_retries_recorded_as_failed(self, monkeypatch):
        """A 503 is retried, then the course is marked FAILED instead of crashing the batch."""
        # Zero out retry backoff so the test doesn't sleep.
        monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)
        calls = []

        def handler(request):
            """Fake Canvas that counts calls and always returns 503."""
            calls.append(request)
            return httpx.Response(503, text="unavailable")

        canvas = _client_with_handler(handler)
        course = {"id": 14, "name": "X", "sis_course_id": None, "workflow_state": "available"}
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.FAILED
        assert len(calls) > 1

    async def test_transport_error_recorded_as_failed(self, monkeypatch):
        """A network error is retried, then the course is marked FAILED."""
        monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)

        def handler(request):
            """Fake Canvas whose connection always fails."""
            raise httpx.ConnectError("boom", request=request)

        canvas = _client_with_handler(handler)
        course = {"id": 15, "name": "X", "sis_course_id": None, "workflow_state": "available"}
        outcome = await apply_action_to_course(canvas, course, action=Action.UNPUBLISH, dry_run=False)
        assert outcome.status == OutcomeStatus.FAILED
        assert outcome.detail


# ---------------------------------------------------------------------------
# PublishCoursesService — term resolution, course listing
# ---------------------------------------------------------------------------

class TestResolveTerm:
    async def test_resolve_by_id(self):
        """A term id is resolved to that term's id and name."""
        def handler(request):
            """Fake Canvas returning two terms."""
            return httpx.Response(200, json=[_term(1, "Fall 2026"), _term(2, "Spring 2027")])

        svc = _service_with_handler(handler)
        term_id, term_name = await svc.resolve_term(term_id=2, term_name=None)
        assert term_id == 2
        assert term_name == "Spring 2027"

    async def test_resolve_by_id_not_found_raises(self):
        """An unknown term id raises TermResolutionError."""
        def handler(request):
            """Fake Canvas returning one term."""
            return httpx.Response(200, json=[_term(1, "Fall 2026")])

        svc = _service_with_handler(handler)
        with pytest.raises(TermResolutionError):
            await svc.resolve_term(term_id=999, term_name=None)

    async def test_resolve_by_exact_name_case_insensitive(self):
        """Term names match case-insensitively."""
        def handler(request):
            """Fake Canvas returning one term."""
            return httpx.Response(200, json=[_term(1, "Fall 2026")])

        svc = _service_with_handler(handler)
        term_id, term_name = await svc.resolve_term(term_id=None, term_name="fall 2026")
        assert term_id == 1
        assert term_name == "Fall 2026"

    async def test_resolve_by_name_no_match_raises_with_hint(self):
        """An unmatched term name raises an error that mentions the name."""
        def handler(request):
            """Fake Canvas returning one term."""
            return httpx.Response(200, json=[_term(1, "Fall 2026")])

        svc = _service_with_handler(handler)
        with pytest.raises(TermResolutionError) as exc_info:
            await svc.resolve_term(term_id=None, term_name="Fall 2027")
        assert "Fall 2027" in str(exc_info.value)

    async def test_resolve_by_name_ambiguous_raises(self):
        """A name matching two terms raises an 'ambiguous' error."""
        def handler(request):
            """Fake Canvas returning two terms with the same name."""
            return httpx.Response(200, json=[_term(1, "Fall"), _term(2, "Fall")])

        svc = _service_with_handler(handler)
        with pytest.raises(TermResolutionError) as exc_info:
            await svc.resolve_term(term_id=None, term_name="Fall")
        assert "Multiple" in str(exc_info.value)

    async def test_neither_id_nor_name_raises(self):
        """Giving neither a term id nor a name raises before calling Canvas."""
        def handler(request):
            """Fake Canvas that fails the test if it is called at all."""
            raise AssertionError("should not call Canvas")

        svc = _service_with_handler(handler)
        with pytest.raises(TermResolutionError):
            await svc.resolve_term(term_id=None, term_name=None)

    async def test_terms_envelope_response_unwrapped(self):
        """The {enrollment_terms: [...]} wrapper Canvas uses is handled."""
        def handler(request):
            """Fake Canvas returning terms inside the enrollment_terms wrapper."""
            return httpx.Response(200, json={"enrollment_terms": [_term(1, "Fall 2026")]})

        svc = _service_with_handler(handler)
        term_id, term_name = await svc.resolve_term(term_id=1, term_name=None)
        assert term_id == 1
        assert term_name == "Fall 2026"


    async def test_resolve_by_name_strips_whitespace(self):
        """Leading/trailing spaces in term names are ignored when matching."""
        def handler(request):
            """Fake Canvas returning a term whose name has extra spaces."""
            return httpx.Response(200, json=[_term(3, "  Spring 2027 ")])

        svc = _service_with_handler(handler)
        term_id, _ = await svc.resolve_term(term_id=None, term_name="spring 2027  ")
        assert term_id == 3

    async def test_name_no_match_hint_lists_substring_matches(self):
        """The no-match error lists terms whose names contain the search text."""
        def handler(request):
            """Fake Canvas returning one near match and one unrelated term."""
            return httpx.Response(200, json=[_term(1, "Fall 2026 Undergrad"), _term(2, "Spring 2027")])

        svc = _service_with_handler(handler)
        with pytest.raises(TermResolutionError) as exc_info:
            await svc.resolve_term(term_id=None, term_name="Fall 2026")
        message = str(exc_info.value)
        assert "Closest matches" in message
        assert "Fall 2026 Undergrad" in message
        assert "Spring 2027" not in message

    async def test_resolve_by_id_without_name_falls_back_to_id_string(self):
        """A term with no name is reported using its id as the name."""
        def handler(request):
            """Fake Canvas returning a term with no name."""
            return httpx.Response(200, json=[{"id": 5}])

        svc = _service_with_handler(handler)
        assert await svc.resolve_term(term_id=5, term_name=None) == (5, "5")

    async def test_term_id_takes_precedence_over_name(self):
        """When both id and name are given, the id is used."""
        def handler(request):
            """Fake Canvas returning two terms."""
            return httpx.Response(200, json=[_term(1, "Fall 2026"), _term(2, "Spring 2027")])

        svc = _service_with_handler(handler)
        assert await svc.resolve_term(term_id=1, term_name="Spring 2027") == (1, "Fall 2026")

    async def test_canvas_error_propagates(self):
        """A Canvas auth error while listing terms is raised, not swallowed."""
        def handler(request):
            """Fake Canvas returning 401."""
            return httpx.Response(401, json={"errors": [{"message": "Invalid access token"}]})

        svc = _service_with_handler(handler)
        with pytest.raises(CanvasApiError):
            await svc.resolve_term(term_id=1, term_name=None)


class TestGetCoursesForTerm:
    async def test_requests_enrollment_counts_via_include(self):
        """Courses are fetched for the right account and term, with enrollment counts included."""
        seen = {}

        def handler(request):
            """Fake Canvas that records the request path and query params."""
            seen["path"] = request.url.path
            seen["params"] = request.url.params
            return httpx.Response(200, json=[{"id": 1, "name": "Course A"}])

        svc = _service_with_handler(handler, account_id=7)
        courses = await svc.get_courses_for_term(42)
        assert courses == [{"id": 1, "name": "Course A"}]
        assert seen["path"] == "/api/v1/accounts/7/courses"
        assert seen["params"].get("enrollment_term_id") == "42"
        assert sorted(seen["params"].get_list("include[]")) == ["teachers", "total_students"]

    async def test_follows_pagination(self):
        """Course listing follows Canvas pagination to the second page."""
        def handler(request):
            """Fake Canvas that serves two pages linked by a Link header."""
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200, json=[{"id": 1}],
                    headers={"Link": '<https://canvas.test/api/v1/accounts/1/courses?page=2>; rel="next"'},
                )
            return httpx.Response(200, json=[{"id": 2}])

        svc = _service_with_handler(handler)
        courses = await svc.get_courses_for_term(42)
        assert [c["id"] for c in courses] == [1, 2]

    async def test_empty_term_returns_empty_list(self):
        """A term with no courses returns an empty list."""
        def handler(request):
            """Fake Canvas returning no courses."""
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        assert await svc.get_courses_for_term(42) == []


class TestListTerms:
    async def test_returns_raw_terms(self):
        """list_terms returns every term Canvas sends."""
        def handler(request):
            """Fake Canvas returning two terms."""
            return httpx.Response(200, json=[_term(1), _term(2)])

        svc = _service_with_handler(handler)
        terms = await svc.list_terms()
        assert len(terms) == 2

    async def test_uses_configured_account(self):
        """list_terms asks for the configured account's terms."""
        seen = {}

        def handler(request):
            """Fake Canvas that records the request path."""
            seen["path"] = request.url.path
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler, account_id=99)
        await svc.list_terms()
        assert seen["path"] == "/api/v1/accounts/99/terms"
