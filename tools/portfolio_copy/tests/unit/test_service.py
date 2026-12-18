"""
Unit tests for PortfolioCopyService (and canvas_ops's polling logic),
using a mocked CanvasClient (httpx.MockTransport) — same idiom as
tools/portfolio_provisioning/tests/unit/test_service.py.

Covers both profiles (Faculty Awards: sub_accounts mode, Tenure &
Promotion: search mode), and the documented historical bugfixes
(numbered as in the reference; #1, RunSummary.env, no longer applies now
that runs always target live, and #2 was a CSS bug):

3. copy_course/_poll_migration only reports success once Canvas's
   migration reports "completed" — raises CourseCopyError on "failed"
   and on timeout, not just fire-and-forget on queue.
4. portfolios_scanned is the shared field name (not portfolios_found).
5. find_portfolio_by_username()'s exact-match heuristic.
"""

from __future__ import annotations

import asyncio
import dataclasses

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.portfolio_copy import canvas_ops
from tools.portfolio_copy.exceptions import CourseCopyError, PortfolioNotFoundError
from tools.portfolio_copy.models import Course
from tools.portfolio_copy.profiles import FACULTY_AWARDS, TENURE_PROMOTION
from tools.portfolio_copy.service import PortfolioCopyService, _parse_emails

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _with_accounts(handler):
    """Wrap a fake Canvas so GET /api/v1/accounts/:id (the run's target check) says the account exists."""
    def wrapped(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if request.method == "GET" and len(parts) == 4 and parts[:3] == ["api", "v1", "accounts"]:
            return httpx.Response(200, json={"id": int(parts[3])})
        return handler(request)

    return wrapped


def _client_with_handler(handler) -> CanvasClient:
    transport = httpx.MockTransport(_with_accounts(handler))
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


FA_COURSES = {
    213: [{"id": 101, "name": "Portfolio A", "course_code": "P-ART-101"}],
    215: [{"id": 102, "name": "Portfolio B", "course_code": "P-THE-200"}],
    216: [],
    214: [],
}


def _fa_handler(*, fail_create=False, migration_state="completed"):
    """Build a CanvasClient whose HTTP calls all go to the given fake handler."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Answer one fake Canvas request."""
        path = request.url.path
        if request.method == "GET" and path.endswith("/courses") and "/accounts/" in path:
            account_id = int(path.split("/accounts/")[1].split("/")[0])
            return httpx.Response(200, json=FA_COURSES.get(account_id, []))
        if request.method == "POST" and path.endswith("/courses"):
            if fail_create:
                return httpx.Response(400, json={"errors": "bad request"})
            return httpx.Response(200, json={"id": 999})
        if request.method == "POST" and "content_migrations" in path:
            return httpx.Response(200, json={"id": 1, "progress_url": f"{BASE_URL}/api/v1/progress/1"})
        if request.method == "GET" and "/progress/" in path:
            return httpx.Response(200, json={"workflow_state": migration_state, "message": "boom"})
        return httpx.Response(404, json={})

    return handler


def _make_fa_service(handler, **kwargs):
    """Build a Faculty Awards service against the given fake Canvas handler."""
    return PortfolioCopyService(canvas=_client_with_handler(handler), profile=FACULTY_AWARDS, **kwargs)


def _tp_handler(*, search_results=None, fail_create=False, migration_state="completed"):
    """Fake Canvas for Tenure & Promotion: answers searches with search_results, creates course 999, reports the migration as migration_state."""
    search_results = search_results if search_results is not None else [
        {"id": 101, "name": "Smith Portfolio", "course_code": "P-SMITH-PORT"}
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        """Answer one fake Canvas request."""
        path = request.url.path
        if request.method == "GET" and path.endswith("/courses") and "search_term" in str(request.url):
            return httpx.Response(200, json=search_results)
        if request.method == "POST" and path.endswith("/courses"):
            if fail_create:
                return httpx.Response(400, json={"errors": "bad request"})
            return httpx.Response(200, json={"id": 999})
        if request.method == "POST" and "content_migrations" in path:
            return httpx.Response(200, json={"id": 1, "progress_url": f"{BASE_URL}/api/v1/progress/1"})
        if request.method == "GET" and "/progress/" in path:
            return httpx.Response(200, json={"workflow_state": migration_state, "message": "boom"})
        return httpx.Response(404, json={})

    return handler


def _make_tp_service(handler, **kwargs):
    """Build a Tenure & Promotion service against the given fake Canvas handler."""
    return PortfolioCopyService(canvas=_client_with_handler(handler), profile=TENURE_PROMOTION, **kwargs)


# ── pure function tests ─────────────────────────────────────────────────────

def test_parse_emails_strips_whitespace():
    """Surrounding spaces are trimmed and the username is the part before '@'."""
    result = _parse_emails(["  jsmith@example.edu  ", "ajones@example.edu"])
    assert result == [
        ("jsmith@example.edu", "jsmith"),
        ("ajones@example.edu", "ajones"),
    ]


def test_parse_emails_skips_blank_lines():
    """Empty and whitespace-only lines are ignored."""
    result = _parse_emails(["jsmith@example.edu", "", "  "])
    assert len(result) == 1


# ── Faculty Awards profile (source_mode = "sub_accounts") ───────────────────

@pytest.mark.asyncio
async def test_fa_dry_run_plans_copies_without_creating():
    """A Faculty Awards dry run lists every portfolio as a planned success with no destination course."""
    service = _make_fa_service(_fa_handler())
    summary = await service.run(dry_run=True)

    assert summary.dry_run is True
    assert summary.profile == "faculty_awards"
    assert summary.portfolios_scanned == 2
    assert all(r.success for r in summary.results)
    assert all(r.dest_id is None for r in summary.results)


@pytest.mark.asyncio
async def test_fa_execute_calls_create_and_copy():
    """Execute mode creates and copies each portfolio and records the new course id."""
    service = _make_fa_service(_fa_handler())
    summary = await service.run(dry_run=False)

    assert summary.copies_succeeded == 2
    assert summary.copies_failed == 0
    assert all(r.dest_id == 999 for r in summary.results)


@pytest.mark.asyncio
async def test_fa_rows_keep_source_code():
    """Result rows carry the original P- source code."""
    service = _make_fa_service(_fa_handler())
    summary = await service.run(dry_run=True)

    assert all(r.source_code.startswith("P-") for r in summary.results)


@pytest.mark.asyncio
async def test_fa_execute_records_failure_on_api_error():
    """A rejected course create is recorded as a failed row for every portfolio, not raised."""
    service = _make_fa_service(_fa_handler(fail_create=True))
    summary = await service.run(dry_run=False)

    assert summary.copies_failed == 2
    assert summary.copies_succeeded == 0
    assert all(not r.success for r in summary.results)


@pytest.mark.asyncio
async def test_fa_uses_portfolios_scanned_field_name():
    """
    Regression test (bugfix #4): the shared field name is
    portfolios_scanned, not the old search-mode-only portfolios_found.
    """
    service = _make_fa_service(_fa_handler())
    summary = await service.run(dry_run=True)
    assert hasattr(summary, "portfolios_scanned")
    assert not hasattr(summary, "portfolios_found")


# ── Tenure & Promotion profile (source_mode = "search") ─────────────────────

@pytest.mark.asyncio
async def test_tp_requires_emails():
    """A search-mode profile with no emails raises ValueError before touching Canvas."""
    service = _make_tp_service(_tp_handler())
    with pytest.raises(ValueError, match="requires a list of emails"):
        await service.run(dry_run=True, emails=None)


@pytest.mark.asyncio
async def test_tp_dry_run_does_not_create():
    """A Tenure & Promotion dry run finds the portfolio but creates nothing."""
    service = _make_tp_service(_tp_handler())
    summary = await service.run(dry_run=True, emails=["jsmith@example.edu"])

    assert summary.dry_run is True
    assert summary.profile == "tenure_promotion"
    assert summary.portfolios_scanned == 1
    assert all(r.dest_id is None for r in summary.results)


@pytest.mark.asyncio
async def test_tp_applies_review_suffix_and_records_email():
    """Execute mode records the email and username on the result row."""
    service = _make_tp_service(_tp_handler())
    summary = await service.run(dry_run=False, emails=["jsmith@example.edu"])

    assert summary.results[0].email == "jsmith@example.edu"
    assert summary.results[0].username == "jsmith"
    assert summary.copies_succeeded == 1


@pytest.mark.asyncio
async def test_tp_not_found_is_recorded_and_does_not_crash():
    """An email with no matching portfolio is counted as not found and the run finishes."""
    service = _make_tp_service(_tp_handler(search_results=[]))
    summary = await service.run(dry_run=False, emails=["nobody@example.edu"])

    assert summary.portfolios_not_found == 1
    assert summary.copies_succeeded == 0
    assert not summary.results[0].success


@pytest.mark.asyncio
async def test_tp_uses_portfolios_scanned_field_name():
    """Regression test (bugfix #4)."""
    service = _make_tp_service(_tp_handler())
    summary = await service.run(dry_run=True, emails=["jsmith@example.edu"])
    assert hasattr(summary, "portfolios_scanned")


# ── find_portfolio_by_username exact-match heuristic (bugfix #5) ────────────

@pytest.mark.asyncio
async def test_find_portfolio_prefers_exact_code_match():
    """Among several hits, the course coded exactly P-<username> wins."""
    results = [
        {"id": 101, "name": "Smith Other", "course_code": "P-SMITH-OTHER"},
        {"id": 102, "name": "Smith Portfolio", "course_code": "P-jsmith"},
    ]
    client = _client_with_handler(_tp_handler(search_results=results))
    course = await canvas_ops.find_portfolio_by_username(client, "jsmith", root_account_id=1)
    assert course.id == 102


@pytest.mark.asyncio
async def test_find_portfolio_falls_back_to_first_when_no_exact_match():
    """With no exact code match, the first search hit is used."""
    results = [
        {"id": 101, "name": "Smith Portfolio", "course_code": "P-SMITH-PORT"},
        {"id": 102, "name": "Smith Other", "course_code": "P-SMITH-OTHER"},
    ]
    client = _client_with_handler(_tp_handler(search_results=results))
    course = await canvas_ops.find_portfolio_by_username(client, "jsmith", root_account_id=1)
    assert course.id == 101


@pytest.mark.asyncio
async def test_find_portfolio_raises_when_not_found():
    """An empty search raises PortfolioNotFoundError naming the username."""
    client = _client_with_handler(_tp_handler(search_results=[]))
    with pytest.raises(PortfolioNotFoundError, match="nobody"):
        await canvas_ops.find_portfolio_by_username(client, "nobody", root_account_id=1)


# ── copy_course / migration polling (bugfix #3) ─────────────────────────────

@pytest.mark.asyncio
async def test_copy_course_raises_on_migration_failure():
    """Regression test (bugfix #3): a 'failed' migration state must raise, not silently succeed."""
    client = _client_with_handler(_fa_handler(migration_state="failed"))
    with pytest.raises(CourseCopyError, match="boom"):
        await canvas_ops.copy_course(client, dest_course_id=999, source_course_id=101, poll_interval=0.01)


@pytest.mark.asyncio
async def test_copy_course_raises_on_timeout():
    """Regression test (bugfix #3): a migration that never completes within the timeout must raise, not be reported as success."""
    client = _client_with_handler(_fa_handler(migration_state="running"))
    with pytest.raises(CourseCopyError, match="had not finished the content copy"):
        await canvas_ops.copy_course(
            client, dest_course_id=999, source_course_id=101,
            poll_interval=0.01, timeout_seconds=0.02,
        )


@pytest.mark.asyncio
async def test_copy_course_polls_until_completed():
    """Confirms copy_course doesn't return the moment Canvas *queues* the migration — it polls until 'completed'."""
    call_count = {"n": 0}
    states = ["running", "running", "completed"]

    def handler(request: httpx.Request) -> httpx.Response:
        """Report 'running' twice, then 'completed', counting each poll."""
        path = request.url.path
        if request.method == "POST" and "content_migrations" in path:
            return httpx.Response(200, json={"id": 1, "progress_url": f"{BASE_URL}/api/v1/progress/1"})
        if request.method == "GET" and "/progress/" in path:
            state = states[min(call_count["n"], len(states) - 1)]
            call_count["n"] += 1
            return httpx.Response(200, json={"workflow_state": state})
        return httpx.Response(404, json={})

    client = _client_with_handler(handler)
    await canvas_ops.copy_course(client, dest_course_id=999, source_course_id=101, poll_interval=0.01)
    assert call_count["n"] == 3


@pytest.mark.asyncio
async def test_copy_course_returns_when_no_progress_url():
    """A response with no progress_url is treated as a successful queue, not an error."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Accept the migration but return no progress_url."""
        if request.method == "POST" and "content_migrations" in request.url.path:
            return httpx.Response(200, json={"id": 1})  # no progress_url
        return httpx.Response(404, json={})

    client = _client_with_handler(handler)
    await canvas_ops.copy_course(client, dest_course_id=999, source_course_id=101)
    # No exception raised, and no polling attempted (nothing to poll)


# ── Safety: dry run never writes ────────────────────────────────────────────

def _write_recorder(inner):
    """Wrap a handler so every non-GET request (a Canvas write) is recorded."""
    writes: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record writes, then delegate to the wrapped handler."""
        if request.method != "GET":
            writes.append(request)
        return inner(request)

    return handler, writes


@pytest.mark.asyncio
async def test_fa_dry_run_sends_no_write_requests():
    """A Faculty Awards dry run only reads from Canvas: zero POST/PUT/DELETE requests."""
    handler, writes = _write_recorder(_fa_handler())
    await _make_fa_service(handler).run(dry_run=True)
    assert writes == []


@pytest.mark.asyncio
async def test_tp_dry_run_sends_no_write_requests():
    """A Tenure & Promotion dry run only reads from Canvas: zero POST/PUT/DELETE requests."""
    handler, writes = _write_recorder(_tp_handler())
    await _make_tp_service(handler).run(dry_run=True, emails=["jsmith@example.edu"])
    assert writes == []


@pytest.mark.asyncio
async def test_run_defaults_to_dry_run():
    """Calling run() with no dry_run argument plans copies without writing."""
    handler, writes = _write_recorder(_fa_handler())
    summary = await _make_fa_service(handler).run()
    assert summary.dry_run is True
    assert writes == []


# ── Execute: what gets written where ────────────────────────────────────────

def _form(request: httpx.Request) -> dict[str, str]:
    """Decode a form-encoded request body into a dict."""
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.mark.asyncio
async def test_fa_execute_creates_courses_with_unchanged_code_in_profile_destination():
    """Execute mode creates each copy in the profile's destination account with the source code and name unchanged."""
    handler, writes = _write_recorder(_fa_handler())
    await _make_fa_service(handler, copy_poll_interval=0).run(dry_run=False)
    creates = [w for w in writes if w.url.path.endswith("/courses")]
    assert {w.url.path for w in creates} == {"/api/v1/accounts/362/courses"}
    assert sorted(_form(w)["course[course_code]"] for w in creates) == ["P-ART-101", "P-THE-200"]
    assert sorted(_form(w)["course[name]"] for w in creates) == ["Portfolio A", "Portfolio B"]


@pytest.mark.asyncio
async def test_execute_uses_overridden_destination_account():
    """A profile with a replaced dest_sub_account_id (the form's target account) creates copies there."""
    profile = dataclasses.replace(FACULTY_AWARDS, dest_sub_account_id=4242)
    handler, writes = _write_recorder(_fa_handler())
    service = PortfolioCopyService(canvas=_client_with_handler(handler), profile=profile, copy_poll_interval=0)
    await service.run(dry_run=False)
    assert {w.url.path for w in writes if w.url.path.endswith("/courses")} == {"/api/v1/accounts/4242/courses"}


@pytest.mark.asyncio
async def test_tp_execute_creates_review_copy_with_r_suffix():
    """Tenure & Promotion copies get code 'P-SMITH-PORT-R' and name 'Smith Portfolio R' in account 368."""
    handler, writes = _write_recorder(_tp_handler())
    await _make_tp_service(handler, copy_poll_interval=0).run(
        dry_run=False, emails=["jsmith@example.edu"],
    )
    create = next(w for w in writes if w.url.path.endswith("/courses"))
    assert create.url.path == "/api/v1/accounts/368/courses"
    assert _form(create) == {"course[name]": "Smith Portfolio R", "course[course_code]": "P-SMITH-PORT-R"}


@pytest.mark.asyncio
async def test_tp_duplicate_emails_are_copied_once():
    """The same email listed twice (any case) creates only one review copy."""
    handler, writes = _write_recorder(_tp_handler())
    summary = await _make_tp_service(handler, copy_poll_interval=0).run(
        dry_run=False, emails=["jsmith@example.edu", "JSmith@Example.edu"],
    )
    assert summary.portfolios_scanned == 1
    assert len([w for w in writes if w.url.path.endswith("/courses")]) == 1


def test_parse_emails_drops_case_insensitive_duplicates():
    """_parse_emails keeps the first spelling of a repeated email and drops the rest."""
    assert _parse_emails(["a@x.edu", "A@X.EDU", "b@x.edu"]) == [("a@x.edu", "a"), ("b@x.edu", "b")]


def test_parse_emails_without_at_sign_uses_whole_entry_as_username():
    """An entry with no '@' is searched as a bare username."""
    assert _parse_emails(["jsmith"]) == [("jsmith", "jsmith")]


def test_parse_emails_empty_list_returns_empty():
    """No emails gives no pairs."""
    assert _parse_emails([]) == []


# ── Partial failures ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_failed_copy_keeps_created_course_id_and_says_so():
    """When the course is created but the migration fails, the row keeps the new course id and the error names it."""
    service = _make_fa_service(_fa_handler(migration_state="failed"), copy_poll_interval=0)
    summary = await service.run(dry_run=False)
    assert summary.copies_failed == 2
    assert all(r.dest_id == 999 for r in summary.results)
    assert all("Created empty course 999" in r.error and "boom" in r.error for r in summary.results)


@pytest.mark.asyncio
async def test_failed_create_leaves_dest_id_empty():
    """When creating the destination course fails, nothing was made, so dest_id stays None."""
    summary = await _make_fa_service(_fa_handler(fail_create=True)).run(dry_run=False)
    assert all(r.dest_id is None for r in summary.results)
    assert all("Created empty course" not in r.error for r in summary.results)


@pytest.mark.asyncio
async def test_one_failed_copy_does_not_stop_the_next():
    """A Canvas rejection for one portfolio is recorded and the remaining portfolios are still copied."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Reject creating the ART copy only."""
        if request.method == "POST" and request.url.path.endswith("/courses"):
            if "P-ART-101" in request.content.decode():
                return httpx.Response(403, json={"errors": "forbidden"})
        return _fa_handler()(request)

    summary = await _make_fa_service(handler, copy_poll_interval=0).run(dry_run=False)
    by_code = {r.source_code: r for r in summary.results}
    assert not by_code["P-ART-101"].success
    assert by_code["P-THE-200"].success
    assert (summary.copies_succeeded, summary.copies_failed) == (1, 1)


@pytest.mark.asyncio
async def test_network_failure_on_one_copy_is_reported_not_raised(monkeypatch):
    """A connection error that outlasts the client's retries fails that copy only, not the run."""
    calls = {"n": 0}

    async def flaky_create(canvas, sub_account_id, name, course_code):
        """Raise a network error on the first create, succeed on the second."""
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("connection reset")
        return 999

    monkeypatch.setattr(canvas_ops, "create_course", flaky_create)
    summary = await _make_fa_service(_fa_handler(), copy_poll_interval=0).run(dry_run=False)
    assert (summary.copies_succeeded, summary.copies_failed) == (1, 1)
    assert "connection reset" in summary.results[0].error


@pytest.mark.asyncio
async def test_sub_account_listing_failure_is_recorded_and_others_continue(monkeypatch):
    """A sub-account whose course list can't be fetched is named in sub_accounts_failed and a warning; the rest still run."""
    real_get_courses = canvas_ops.get_courses

    async def get_courses(canvas, account_id):
        """Fail for the HSS sub-account (213) with a network error, otherwise behave normally."""
        if account_id == 213:
            raise httpx.ReadTimeout("timed out")
        return await real_get_courses(canvas, account_id)

    monkeypatch.setattr(canvas_ops, "get_courses", get_courses)
    events = []
    service = _make_fa_service(_fa_handler(), emit=lambda t, **d: events.append((t, d)))
    summary = await service.run(dry_run=True)
    assert summary.sub_accounts_failed == ["HSS Portfolios"]
    assert [r.source_id for r in summary.results] == [102]
    assert any(t == "warning" and "HSS Portfolios" in d["message"] for t, d in events)


@pytest.mark.asyncio
async def test_sub_account_403_is_recorded():
    """A Canvas 403 listing a sub-account is recorded in sub_accounts_failed, not raised."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Forbid account 215's course list."""
        if request.method == "GET" and "/accounts/215/" in request.url.path:
            return httpx.Response(403, json={"errors": "forbidden"})
        return _fa_handler()(request)

    summary = await _make_fa_service(handler).run(dry_run=True)
    assert summary.sub_accounts_failed == ["Natural and Applied Science Portfolios"]
    assert summary.portfolios_scanned == 1


@pytest.mark.asyncio
async def test_tp_lookup_network_error_marks_email_and_continues(monkeypatch):
    """A network error looking up one email records that email as not found and moves to the next."""
    real_find = canvas_ops.find_portfolio_by_username

    async def find(canvas, username, root_account_id):
        """Fail the lookup for 'bad', defer to the real search otherwise."""
        if username == "bad":
            raise httpx.ConnectError("refused")
        return await real_find(canvas, username, root_account_id=root_account_id)

    monkeypatch.setattr(canvas_ops, "find_portfolio_by_username", find)
    summary = await _make_tp_service(_tp_handler()).run(
        dry_run=True, emails=["bad@example.edu", "jsmith@example.edu"],
    )
    assert summary.portfolios_not_found == 1
    assert summary.results[0].email == "bad@example.edu" and not summary.results[0].success
    assert summary.results[1].success


@pytest.mark.asyncio
async def test_tp_lookup_403_marks_email_not_found():
    """A Canvas 403 on the search is recorded against that email, not raised."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Forbid every search."""
        return httpx.Response(403, json={"errors": "forbidden"})

    summary = await _make_tp_service(handler).run(dry_run=True, emails=["jsmith@example.edu"])
    assert summary.portfolios_not_found == 1
    assert summary.results[0].source_id is None


@pytest.mark.asyncio
async def test_null_course_code_from_canvas_does_not_crash_the_run():
    """A source course with a null course_code is still planned, with an empty code."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Return one course with null name and code from account 213."""
        if request.method == "GET" and "/accounts/213/" in request.url.path:
            return httpx.Response(200, json=[{"id": 1, "name": None, "course_code": None}])
        return _fa_handler()(request)

    events = []
    service = _make_fa_service(handler, emit=lambda t, **d: events.append((t, d)))
    summary = await service.run(dry_run=True)
    assert summary.results[0].source_id == 1 and summary.results[0].success
    assert any("->  (id=1)" in d.get("message", "") for _, d in events)


@pytest.mark.asyncio
async def test_empty_sub_accounts_produce_an_empty_summary():
    """When every source sub-account is empty the run succeeds with zero rows."""
    def handler(request: httpx.Request) -> httpx.Response:
        """Every listing is empty."""
        return httpx.Response(200, json=[])

    summary = await _make_fa_service(handler).run(dry_run=False)
    assert summary.results == [] and summary.portfolios_scanned == 0


# ── Progress events ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_emits_start_then_progress_events():
    """run() emits a start event with profile and mode, then progress messages naming each planned copy."""
    events = []
    service = _make_fa_service(_fa_handler(), emit=lambda t, **d: events.append((t, d)))
    await service.run(dry_run=True)
    assert events[0] == ("start", {"profile": "faculty_awards", "mode": "DRY RUN"})
    messages = [d["message"] for t, d in events if t == "progress"]
    assert "Copies will be created in account 362" in messages
    assert any("P-ART-101 -> P-ART-101 (id=101)" in m for m in messages)


# ── Cancellation ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cancel_during_copy_stops_further_canvas_writes():
    """Cancelling while a migration is being polled stops the run: no later portfolio is created."""
    polling = asyncio.Event()
    writes: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        """Record writes; hang on the progress poll so the test can cancel mid-copy."""
        if request.method != "GET":
            writes.append(request.url.path)
        if request.method == "GET" and "/progress/" in request.url.path:
            polling.set()
            await asyncio.sleep(3600)
        return _fa_handler()(request)

    service = _make_fa_service(handler, copy_poll_interval=0)
    task = asyncio.create_task(service.run(dry_run=False))
    await asyncio.wait_for(polling.wait(), timeout=2)
    writes_at_cancel = list(writes)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert writes == writes_at_cancel
    assert len([w for w in writes if w.endswith("/courses")]) == 1


# ── Missing sub-accounts: plain-English messages ─────────────────────────────

def _missing_account(account_id, handler):
    """Fake Canvas where GET /api/v1/accounts/<account_id> (and its course list) is a 404."""
    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith(f"/api/v1/accounts/{account_id}"):
            return httpx.Response(404, json={"errors": [{"message": "The specified resource does not exist."}]})
        return handler(request)

    return wrapped


@pytest.mark.asyncio
async def test_missing_target_account_stops_the_run_with_a_plain_message():
    """A target sub-account that doesn't exist ends the run before anything else, in plain words."""
    from tools.portfolio_copy.exceptions import TargetAccountNotFoundError
    handler, writes = _write_recorder(_missing_account(368, _tp_handler()))
    # Build the client directly: _client_with_handler would answer the account check itself.
    canvas = CanvasClient(base_url=BASE_URL, token=TOKEN,
                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    service = PortfolioCopyService(canvas=canvas, profile=TENURE_PROMOTION)
    with pytest.raises(TargetAccountNotFoundError) as info:
        await service.run(dry_run=False, emails=["jsmith@example.edu"], overwrite=True)
    message = str(info.value)
    assert message == ("Sub-account 368 does not exist on canvas.test. "
                       "Check the Target account ID. Nothing was changed in Canvas.")
    assert "404" not in message and "{" not in message
    assert writes == []


@pytest.mark.asyncio
async def test_missing_source_sub_account_warning_is_plain():
    """A Faculty Awards source sub-account that doesn't exist gets a readable warning; the others still run."""
    events = []
    service = _make_fa_service(_missing_account(213, _fa_handler()), emit=lambda t, **d: events.append((t, d)))
    summary = await service.run(dry_run=True)
    warnings = [d["message"] for t, d in events if t == "warning"]
    assert warnings == ["HSS Portfolios (sub-account 213) does not exist on canvas.test, so its portfolios were not copied."]
    assert summary.sub_accounts_failed == ["HSS Portfolios"] and summary.portfolios_scanned == 1


@pytest.mark.asyncio
async def test_long_copy_reports_progress_every_30_seconds(monkeypatch):
    """While Canvas is still copying, the progress line says so (state, minutes, when the tool gives up)."""
    clock = iter(range(0, 10_000, 20))  # each clock read moves 20 s on
    monkeypatch.setattr(canvas_ops.time, "monotonic", lambda: next(clock))
    events = []
    service = _make_tp_service(_tp_handler(migration_state="queued"), copy_poll_interval=0,
                               copy_timeout_seconds=120, emit=lambda t, **d: events.append((t, d)))
    summary = await service.run(dry_run=False, emails=["jsmith@example.edu"])
    messages = [d["message"] for t, d in events if t == "progress"]
    assert "Looking up the portfolio for jsmith@example.edu (1 of 1)" in messages
    still = [m for m in messages if "Still copying" in m]
    assert still and "Canvas says 'queued'" in still[0] and "stops waiting at 2 min" in still[0]
    assert not summary.results[0].success
    assert "had not finished the content copy after 2 min" in summary.results[0].error
