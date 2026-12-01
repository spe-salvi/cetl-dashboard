"""Unit tests for run_users_without_sis_audit: rows, stats, and the events it emits."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry
from tools.users_without_sis_id.orchestration import run_users_without_sis_audit

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _canvas_with_handler(handler) -> CanvasClient:
    """Build a Canvas client whose every request is answered by `handler`."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


def _user(id, sis_user_id=None):
    """A Canvas user JSON object; last_login is null like a never-logged-in account."""
    return {
        "id": id, "sis_user_id": sis_user_id, "name": f"User {id}",
        "sortable_name": f"{id}, User", "login_id": f"user{id}",
        "email": f"user{id}@test.edu", "created_at": "2026-01-01T00:00:00Z",
        "last_login": None,
    }


@pytest.fixture(autouse=True)
def canvas_env(monkeypatch):
    """Point the shared settings at a fake Canvas with account 1 as the default."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    monkeypatch.setenv("CANVAS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CANVAS_TOKEN", TOKEN)


class TestBasicRun:
    async def test_rows_and_stats_without_verification(self):
        """With verification off, rows are the SIS-less users and stats count them."""
        def handler(request):
            return httpx.Response(200, json=[
                _user(1, sis_user_id="SIS-1"),
                _user(2, sis_user_id=None),
            ])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": False}, canvas=canvas,
            ),
        )
        await job._task

        assert len(job.result["rows"]) == 1
        assert job.result["rows"][0]["id"] == 2
        assert job.result["stats"]["total_scanned"] == 2
        assert job.result["stats"]["without_sis_id"] == 1

    async def test_verify_logins_removes_false_positive(self):
        """A candidate with an SIS ID on a secondary login is dropped from the rows."""
        def handler(request):
            url = str(request.url)
            if "/logins" in url:
                return httpx.Response(200, json=[{"sis_user_id": "HIDDEN"}])
            return httpx.Response(200, json=[_user(1, sis_user_id=None)])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": True}, canvas=canvas,
            ),
        )
        await job._task

        assert job.result["rows"] == []
        assert job.result["stats"]["without_sis_id"] == 0

    async def test_permission_warning_flagged_in_stats(self):
        """An account where nobody has an SIS ID sets stats.permission_warning."""
        def handler(request):
            return httpx.Response(200, json=[_user(1, sis_user_id=None)])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": False}, canvas=canvas,
            ),
        )
        await job._task
        assert job.result["stats"]["permission_warning"] is True

    async def test_warning_event_emitted_when_flagged(self):
        """The permission problem is also sent as a warning event on the stream."""
        def handler(request):
            return httpx.Response(200, json=[_user(1, sis_user_id=None)])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": False}, canvas=canvas,
            ),
        )
        events = [e async for e in job.stream()]
        assert any(e.type == "warning" for e in events)

    async def test_no_warning_event_when_not_flagged(self):
        """A normal account produces no warning event."""
        def handler(request):
            return httpx.Response(200, json=[_user(1, sis_user_id="SIS-1")])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": False}, canvas=canvas,
            ),
        )
        events = [e async for e in job.stream()]
        assert not any(e.type == "warning" for e in events)

    async def test_rows_sorted_by_sortable_name(self):
        """Rows come back ordered by sortable name."""
        def handler(request):
            return httpx.Response(200, json=[
                {**_user(1, sis_user_id=None), "sortable_name": "Zebra"},
                {**_user(2, sis_user_id=None), "sortable_name": "Apple"},
            ])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"verify_logins": False}, canvas=canvas,
            ),
        )
        await job._task
        names = [r["sortable_name"] for r in job.result["rows"]]
        assert names == ["Apple", "Zebra"]

    async def test_account_id_override(self):
        """An account_id in the request replaces the CANVAS_ACCOUNT_ID default."""
        seen_urls = []

        def handler(request):
            seen_urls.append(str(request.url))
            return httpx.Response(200, json=[])

        canvas = _canvas_with_handler(handler)
        registry = JobRegistry()
        job = registry.submit(
            tool="users_without_sis_id",
            work=lambda j: run_users_without_sis_audit(
                j, {"account_id": 99, "verify_logins": False}, canvas=canvas,
            ),
        )
        await job._task
        assert "/accounts/99/users" in seen_urls[0]


def _run(handler, request_data):
    """Submit the report against a fake Canvas and return the job."""
    canvas = _canvas_with_handler(handler)
    registry = JobRegistry()
    return registry.submit(
        tool="users_without_sis_id",
        work=lambda j: run_users_without_sis_audit(j, request_data, canvas=canvas),
    )


def _logins_handler(logins_by_user: dict, users: list):
    """Answer the account user list with ``users`` and each /logins call from ``logins_by_user``.

    A value that is an int is returned as that HTTP status instead of a login list.
    """
    def handler(request):
        url = str(request.url)
        if "/logins" in url:
            uid = int(url.split("/users/")[1].split("/")[0])
            value = logins_by_user.get(uid, [])
            if isinstance(value, int):
                return httpx.Response(value)
            return httpx.Response(200, json=value)
        return httpx.Response(200, json=users)
    return handler


class TestVerification:
    async def test_progress_event_per_candidate(self):
        """Verification emits a 0% event, then one progress event per candidate up to 100%."""
        users = [_user(1, "SIS-1"), _user(2), _user(3), _user(4)]
        job = _run(_logins_handler({}, users), {"verify_logins": True})
        events = [e async for e in job.stream()]

        progress = [e.data for e in events if e.type == "progress"]
        assert [(p["completed"], p["total"]) for p in progress] == [(0, 3), (1, 3), (2, 3), (3, 3)]
        assert progress[-1]["pct"] == 100

    async def test_final_progress_total_is_candidate_count_not_confirmed_count(self):
        """When verification drops users, the bar's total still reflects everyone checked."""
        users = [_user(1, "SIS-1"), _user(2), _user(3)]
        job = _run(_logins_handler({2: [{"sis_user_id": "HIDDEN"}]}, users), {"verify_logins": True})
        events = [e async for e in job.stream()]

        last = [e.data for e in events if e.type == "progress"][-1]
        assert (last["completed"], last["total"]) == (2, 2)
        assert job.result["stats"]["without_sis_id"] == 1

    async def test_one_failed_logins_lookup_does_not_fail_the_job(self):
        """A 403 on one user's logins keeps that user, warns, and counts it in stats.unverified."""
        users = [_user(1, "SIS-1"), _user(2), _user(3)]
        job = _run(_logins_handler({2: 403}, users), {"verify_logins": True})
        events = [e async for e in job.stream()]

        assert events[-1].type == "result"
        assert {r["id"] for r in job.result["rows"]} == {2, 3}
        assert job.result["stats"]["unverified"] == 1
        warnings = [e.data["message"] for e in events if e.type == "warning"]
        assert len(warnings) == 1
        assert "1 user(s)" in warnings[0]
        assert "2" in warnings[0]

    async def test_unverified_warning_truncates_long_id_lists(self):
        """With many failed lookups the warning names the first 20 ids and counts the rest."""
        users = [_user(1, "SIS-1")] + [_user(i) for i in range(100, 125)]
        job = _run(_logins_handler({i: 404 for i in range(100, 125)}, users), {"verify_logins": True})
        events = [e async for e in job.stream()]

        message = next(e.data["message"] for e in events if e.type == "warning")
        assert "25 user(s)" in message
        assert "(+5 more)" in message

    async def test_no_verification_calls_when_no_candidates(self):
        """If everyone has an SIS ID, the Logins API is never called and no progress is sent."""
        seen = []

        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(200, json=[_user(1, "SIS-1")])

        job = _run(handler, {"verify_logins": True})
        events = [e async for e in job.stream()]

        assert not any("/logins" in u for u in seen)
        assert not any(e.type == "progress" for e in events)
        assert job.result["stats"]["unverified"] == 0

    async def test_verify_logins_defaults_to_true(self):
        """A request with no verify_logins key still runs the Logins check."""
        seen = []

        def handler(request):
            seen.append(str(request.url))
            if "/logins" in str(request.url):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[_user(1, "SIS-1"), _user(2)])

        job = _run(handler, {})
        await job._task

        assert any("/users/2/logins" in u for u in seen)
        assert job.result["stats"]["verify_logins"] is True


class TestFailures:
    async def test_account_scan_error_fails_the_job(self):
        """If the account user list itself can't be read, the job ends in an error event."""
        def handler(request):
            return httpx.Response(401)

        job = _run(handler, {"verify_logins": False})
        events = [e async for e in job.stream()]

        assert events[-1].type == "error"
        assert job.result is None

    async def test_default_account_from_env(self):
        """With no account_id in the request, CANVAS_ACCOUNT_ID picks the account."""
        seen = []

        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(200, json=[])

        job = _run(handler, {"verify_logins": False})
        await job._task
        assert "/accounts/1/users" in seen[0]

    async def test_result_includes_metrics(self):
        """The result carries a metrics snapshot alongside rows and stats."""
        job = _run(lambda r: httpx.Response(200, json=[]), {"verify_logins": False})
        await job._task
        assert set(job.result) == {"rows", "stats", "metrics"}
        assert isinstance(job.result["metrics"], dict)