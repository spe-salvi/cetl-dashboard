"""
Unit tests for ProvisioningService, using a mocked CanvasClient
(httpx.MockTransport) — same idiom as
tools/delete_inactive/tests/unit/test_orchestration.py's
_client_with_handler.

Covers: blank-query guards (never reach Canvas), department fuzzy
resolution (confident / ambiguous / not-found), professor resolution
by candidate count, overrides (and the guard that keeps a sub-account
override inside the portfolio tree), dry-run vs execute, and Canvas
failures being reported on the row instead of raising out of
provision_one.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.portfolio_provisioning.exceptions import (
    DepartmentAmbiguousError,
    DepartmentNotFoundError,
    UserNotFoundError,
)
from tools.portfolio_provisioning.models import ProvisionRequest, UserCandidate
from tools.portfolio_provisioning.service import ProvisioningService, _format_user_candidate

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


@pytest.fixture
def no_retry_sleep(monkeypatch):
    """Make the shared retry decorator's backoff sleep zero seconds so 5xx/network tests run fast."""
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


def _client_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP traffic is answered by `handler` instead of a real Canvas."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


async def _never_choose(*_args):
    """Disambiguation callback that always defers, like the API routes use."""
    return None


SUB_ACCOUNTS = [
    {"id": 5, "name": "History", "parent_account_id": 1},
    {"id": 6, "name": "Art History", "parent_account_id": 1},
]

# Two departments with the same name under different colleges: a real
# way for a department query to be genuinely ambiguous.
DUPLICATE_THEOLOGY = [
    {"id": 7, "name": "Theology", "parent_account_id": 100},
    {"id": 8, "name": "Theology", "parent_account_id": 101},
]

USER = {
    "id": 100, "name": "John Smith", "email": "jsmith@school.edu",
    "login_id": "jsmith", "sis_user_id": "S100",
}


def _routed_handler(
    *, users=None, sub_accounts=None, create_course_response=None, enroll_response=None,
    fail_create=False, fail_enroll=False,
):
    """Fake Canvas that answers the five endpoints this tool uses, with knobs for failures."""
    users = users if users is not None else [USER]
    sub_accounts = sub_accounts if sub_accounts is not None else SUB_ACCOUNTS

    def handler(request: httpx.Request) -> httpx.Response:
        """Route one request to a canned response by method and path."""
        path = request.url.path
        if request.method == "GET" and path.endswith("/sub_accounts"):
            return httpx.Response(200, json=sub_accounts)
        if request.method == "GET" and path.endswith("/users") and "search_term" in str(request.url):
            return httpx.Response(200, json=users)
        if request.method == "GET" and "/users/" in path:
            user_id = int(path.rsplit("/", 1)[1])
            match = next((u for u in users if u["id"] == user_id), None)
            if match is None:
                return httpx.Response(404, json={"errors": "not found"})
            return httpx.Response(200, json=match)
        if request.method == "POST" and path.endswith("/courses"):
            if fail_create:
                return httpx.Response(400, json={"errors": "sis_source_id is already in use"})
            return httpx.Response(200, json=create_course_response or {"id": 999})
        if request.method == "POST" and "/enrollments" in path:
            if fail_enroll:
                return httpx.Response(403, json={"errors": "unauthorized"})
            return httpx.Response(200, json=enroll_response or {"id": 5000})
        return httpx.Response(404, json={"error": "unhandled", "path": path})

    return handler


def _recording(handler, calls):
    """Wrap a handler so every request is appended to `calls` as (method, path)."""
    def wrapped(request):
        """Record, then delegate."""
        calls.append((request.method, request.url.path))
        return handler(request)
    return wrapped


def _posts(calls):
    """Just the write requests (POSTs) from a recorded call list."""
    return [c for c in calls if c[0] == "POST"]


def _service(canvas, *, choose_department=_never_choose, choose_professor=_never_choose, threshold=90.0):
    """Build a ProvisioningService rooted at portfolio account 212 / search account 1."""
    return ProvisioningService(
        canvas=canvas,
        portfolio_root_account_id=212,
        user_search_root_account_id=1,
        confidence_threshold=threshold,
        choose_department=choose_department,
        choose_professor=choose_professor,
    )


class TestBlankGuards:
    async def test_blank_professor_never_calls_canvas(self):
        """A blank professor query raises UserNotFoundError without a Canvas request."""
        calls = []

        def handler(request):
            """Record and answer with an empty list."""
            calls.append(request.url.path)
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        service = _service(canvas)
        with pytest.raises(UserNotFoundError):
            await service.resolve_professor("")
        assert calls == []

    async def test_blank_department_never_calls_canvas(self):
        """A whitespace-only department raises DepartmentNotFoundError without a Canvas request."""
        calls = []

        def handler(request):
            """Record and answer with an empty list."""
            calls.append(request.url.path)
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        service = _service(canvas)
        with pytest.raises(DepartmentNotFoundError):
            await service.resolve_department("   ")
        assert calls == []

    async def test_provision_one_with_blank_professor_never_calls_canvas(self):
        """provision_one turns a blank professor into a failed row and never touches Canvas."""
        calls = []

        def handler(request):
            """Record and answer with an empty list."""
            calls.append(request.url.path)
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        service = _service(canvas)
        request = ProvisionRequest(professor_query="", department_query="History")
        result = await service.provision_one(request, dry_run=True)
        assert not result.success
        assert not result.needs_review
        assert calls == []


class TestDepartmentResolution:
    async def test_confident_exact_match(self):
        """An exact department name resolves to that sub-account."""
        canvas = _client_with_handler(_routed_handler())
        service = _service(canvas)
        sub_account = await service.resolve_department("History")
        assert sub_account.id == 5

    async def test_no_match_raises_not_found(self):
        """A query nothing in the tree scores above the threshold raises DepartmentNotFoundError."""
        canvas = _client_with_handler(_routed_handler())
        service = _service(canvas)
        with pytest.raises(DepartmentNotFoundError, match="threshold"):
            await service.resolve_department("Completely Unrelated Query Zzz")

    async def test_tied_matches_with_deferring_callback_raise_ambiguous(self):
        """Two equally good matches with no pick raise DepartmentAmbiguousError carrying both."""
        canvas = _client_with_handler(_routed_handler(sub_accounts=DUPLICATE_THEOLOGY))
        service = _service(canvas)
        with pytest.raises(DepartmentAmbiguousError) as exc_info:
            await service.resolve_department("Theology")
        assert sorted(m.candidate.id for m in exc_info.value.candidates) == [7, 8]

    async def test_tied_matches_use_the_callbacks_pick(self):
        """When the disambiguation callback picks a candidate, that sub-account is returned."""
        async def pick_second(matches):
            """Choose the sub-account with ID 8."""
            return next(m for m in matches if m.candidate.id == 8)

        canvas = _client_with_handler(_routed_handler(sub_accounts=DUPLICATE_THEOLOGY))
        service = _service(canvas, choose_department=pick_second)
        sub_account = await service.resolve_department("Theology")
        assert sub_account.id == 8

    async def test_empty_tree_raises_not_found(self):
        """With no sub-accounts under the portfolio root, every department is not found."""
        canvas = _client_with_handler(_routed_handler(sub_accounts=[]))
        service = _service(canvas)
        with pytest.raises(DepartmentNotFoundError):
            await service.resolve_department("History")


class TestProfessorResolution:
    async def test_single_candidate_is_confident(self):
        """Exactly one search result is taken as the professor."""
        canvas = _client_with_handler(_routed_handler(users=[USER]))
        service = _service(canvas)
        user = await service.resolve_professor("jsmith")
        assert user.id == 100
        assert user.login_id == "jsmith"

    async def test_zero_candidates_not_found(self):
        """No search results raises UserNotFoundError."""
        canvas = _client_with_handler(_routed_handler(users=[]))
        service = _service(canvas)
        with pytest.raises(UserNotFoundError):
            await service.resolve_professor("nobody")

    async def test_multiple_candidates_deferred_is_needs_review(self):
        """Two search results with no pick make the row needs_review with both user IDs."""
        two_users = [USER, {**USER, "id": 101, "name": "Jane Smith", "login_id": "jsmith2"}]
        canvas = _client_with_handler(_routed_handler(users=two_users))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="smith", department_query="History")
        result = await service.provision_one(request, dry_run=True)
        assert result.needs_review is True
        assert result.user is None
        assert result.candidate_ids == [100, 101]
        assert result.candidates == ["John Smith (jsmith@school.edu)", "Jane Smith (jsmith@school.edu)"]

    async def test_searches_the_institution_root_not_the_portfolio_root(self):
        """Professor search goes to account 1, since a new hire has nothing under the portfolio account yet."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        await _service(canvas).resolve_professor("jsmith")
        assert ("GET", "/api/v1/accounts/1/users") in calls


class TestFormatUserCandidate:
    def test_prefers_email_then_sis_then_login(self):
        """The label shows the email when present, otherwise the SIS ID, otherwise the login."""
        base = dict(id=1, name="Ann", email=None, login_id="ann", sis_user_id=None)
        assert _format_user_candidate(UserCandidate(**{**base, "email": "a@x.edu", "sis_user_id": "S1"})) == "Ann (a@x.edu)"
        assert _format_user_candidate(UserCandidate(**{**base, "sis_user_id": "S1"})) == "Ann (S1)"
        assert _format_user_candidate(UserCandidate(**base)) == "Ann (ann)"
        assert _format_user_candidate(UserCandidate(**{**base, "login_id": None})) == "Ann"

    def test_blank_name_falls_back_to_user_id(self):
        """A user with no name still gets a readable label instead of an empty or None one."""
        user = UserCandidate(id=55, name="", email=None, login_id=None, sis_user_id=None)
        assert _format_user_candidate(user) == "Canvas user 55"


class TestProvisionOne:
    async def test_dry_run_does_not_create_or_enroll(self):
        """Dry run resolves and builds the course code but sends no POST to Canvas."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await service.provision_one(request, dry_run=True)
        assert result.success is True
        assert result.course_code == "P-jsmith"
        assert result.course_id is None
        assert _posts(calls) == []

    async def test_dry_run_with_both_overrides_still_writes_nothing(self):
        """Overrides skip resolution but dry run still never POSTs."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        request = ProvisionRequest(
            professor_query="x", department_query="y", user_id_override=100, sub_account_id_override=5,
        )
        result = await _service(canvas).provision_one(request, dry_run=True)
        assert result.success is True
        assert _posts(calls) == []

    async def test_execute_creates_course_and_enrolls(self):
        """A live run creates the course in the resolved sub-account, then enrolls the professor in it."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await service.provision_one(request, dry_run=False)
        assert result.success is True
        assert result.course_id == 999
        assert _posts(calls) == [
            ("POST", "/api/v1/accounts/5/courses"),
            ("POST", "/api/v1/courses/999/enrollments"),
        ]

    async def test_create_course_failure_does_not_raise(self):
        """A rejected course create (e.g. duplicate SIS ID) fails the row and skips enrollment."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(fail_create=True), calls))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await service.provision_one(request, dry_run=False)
        assert result.success is False
        assert "already in use" in result.error
        assert result.course_id is None
        assert not any("/enrollments" in path for _, path in calls)

    async def test_enrollment_failure_keeps_new_course_id_on_failed_row(self):
        """If enrolling fails after the course was created, the row fails but still reports the course ID."""
        canvas = _client_with_handler(_routed_handler(fail_enroll=True))
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await _service(canvas).provision_one(request, dry_run=False)
        assert result.success is False
        assert result.course_id == 999
        assert "403" in result.error

    async def test_user_id_override_skips_search(self):
        """A user ID override fetches that user directly instead of searching."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="ignored", department_query="History", user_id_override=100)
        result = await service.provision_one(request, dry_run=True)
        assert result.success is True
        assert ("GET", "/api/v1/users/100") in calls
        assert ("GET", "/api/v1/accounts/1/users") not in calls

    async def test_unknown_user_id_override_fails_row(self):
        """A user ID override Canvas doesn't know (404) fails the row with a message naming the ID."""
        canvas = _client_with_handler(_routed_handler())
        request = ProvisionRequest(professor_query="x", department_query="History", user_id_override=12345)
        result = await _service(canvas).provision_one(request, dry_run=True)
        assert result.success is False
        assert "user ID 12345" in result.error

    async def test_sub_account_override_skips_matching(self):
        """A sub-account override inside the portfolio tree is used as-is, with its real name."""
        canvas = _client_with_handler(_routed_handler())
        service = _service(canvas)
        request = ProvisionRequest(
            professor_query="jsmith", department_query="ignored", sub_account_id_override=6,
        )
        result = await service.provision_one(request, dry_run=True)
        assert result.success is True
        assert result.sub_account.id == 6
        assert result.sub_account.name == "Art History"

    async def test_sub_account_override_outside_portfolio_tree_is_refused(self):
        """An override ID that isn't under the portfolio root fails the row and creates nothing, even live."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        request = ProvisionRequest(
            professor_query="jsmith", department_query="History", sub_account_id_override=1,
        )
        result = await _service(canvas).provision_one(request, dry_run=False)
        assert result.success is False
        assert "not inside the portfolio account tree" in result.error
        assert result.course_code is None
        assert _posts(calls) == []

    async def test_missing_login_id_fails_cleanly(self):
        """A professor with no Canvas login ID can't get a course code, so the row fails."""
        user_no_login = {**USER, "login_id": None}
        canvas = _client_with_handler(_routed_handler(users=[user_no_login]))
        service = _service(canvas)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await service.provision_one(request, dry_run=True)
        assert result.success is False
        assert "login ID" in result.error

    async def test_ambiguous_department_is_needs_review_with_user_kept(self):
        """An ambiguous department makes the row needs_review, keeping the resolved professor."""
        canvas = _client_with_handler(_routed_handler(sub_accounts=DUPLICATE_THEOLOGY))
        request = ProvisionRequest(professor_query="jsmith", department_query="Theology")
        result = await _service(canvas).provision_one(request, dry_run=False)
        assert result.needs_review is True
        assert result.user.id == 100
        assert sorted(result.candidate_ids) == [7, 8]
        assert result.candidates == ["Theology", "Theology"]

    async def test_user_search_server_error_fails_row_without_raising(self, no_retry_sleep):
        """A 5xx from the user search (after retries) is reported on the row, not raised."""
        def handler(request):
            """Fail every user search with a 503."""
            if "search_term" in str(request.url):
                return httpx.Response(503)
            return _routed_handler()(request)

        canvas = _client_with_handler(handler)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await _service(canvas).provision_one(request, dry_run=False)
        assert result.success is False
        assert result.error.startswith("Canvas lookup failed")

    async def test_sub_account_tree_forbidden_fails_row_without_raising(self):
        """A 403 on the sub-account tree is reported on the row, not raised."""
        def handler(request):
            """Refuse the sub-account listing."""
            if request.url.path.endswith("/sub_accounts"):
                return httpx.Response(403, json={"errors": "unauthorized"})
            return _routed_handler()(request)

        canvas = _client_with_handler(handler)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await _service(canvas).provision_one(request, dry_run=True)
        assert result.success is False
        assert "403" in result.error

    async def test_network_error_during_lookup_fails_row_without_raising(self, no_retry_sleep):
        """A connection error that outlasts the client's retries fails the row instead of the batch."""
        def handler(request):
            """Simulate Canvas being unreachable."""
            raise httpx.ConnectError("connection refused")

        canvas = _client_with_handler(handler)
        request = ProvisionRequest(professor_query="jsmith", department_query="History")
        result = await _service(canvas).provision_one(request, dry_run=True)
        assert result.success is False
        assert "Canvas lookup failed" in result.error


class TestRunBatch:
    async def test_run_batch_reports_progress_and_reuses_tree_cache(self):
        """Progress is reported after each row and the sub-account tree is fetched only once."""
        tree_fetches = []

        def handler(request):
            """Count tree fetches, then delegate."""
            if request.url.path.endswith("/sub_accounts"):
                tree_fetches.append(1)
            return _routed_handler()(request)

        canvas = _client_with_handler(handler)
        service = _service(canvas)
        requests = [
            ProvisionRequest(professor_query="jsmith", department_query="History"),
            ProvisionRequest(professor_query="jsmith", department_query="History"),
        ]
        progress_calls = []

        async def on_progress(i, total, result):
            """Record (completed, total)."""
            progress_calls.append((i, total))

        results = await service.run_batch(requests, dry_run=True, on_progress=on_progress)
        assert len(results) == 2
        assert progress_calls == [(1, 2), (2, 2)]
        assert len(tree_fetches) == 1

    async def test_one_failing_row_does_not_stop_the_rest(self, no_retry_sleep):
        """A row whose user search fails is reported and the next row still runs."""
        def handler(request):
            """Fail the search for 'broken' only."""
            if request.url.params.get("search_term") == "broken":
                return httpx.Response(500)
            return _routed_handler()(request)

        canvas = _client_with_handler(handler)
        requests = [
            ProvisionRequest(professor_query="broken", department_query="History"),
            ProvisionRequest(professor_query="jsmith", department_query="History"),
        ]
        results = await _service(canvas).run_batch(requests, dry_run=True)
        assert [r.success for r in results] == [False, True]

    async def test_empty_batch_returns_no_results(self):
        """An empty request list returns an empty result list without calling Canvas."""
        calls = []
        canvas = _client_with_handler(_recording(_routed_handler(), calls))
        assert await _service(canvas).run_batch([], dry_run=False) == []
        assert calls == []
