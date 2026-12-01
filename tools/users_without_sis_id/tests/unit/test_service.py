"""Unit tests for UsersWithoutSisService: the account user scan and the Logins cross-check."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.users_without_sis_id.models import UserRecord
from tools.users_without_sis_id.service import UsersWithoutSisService

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _service_with_handler(handler, account_id: int = 1) -> UsersWithoutSisService:
    """Build a service whose Canvas client answers every request with ``handler``."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    canvas = CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)
    return UsersWithoutSisService(canvas, account_id=account_id)


def _user(id=1, sis_user_id=None, name="User One", sortable_name="One, User"):
    """A Canvas user JSON object with every field the report reads."""
    return {
        "id": id, "sis_user_id": sis_user_id, "name": name,
        "sortable_name": sortable_name, "login_id": f"user{id}",
        "email": f"user{id}@test.edu", "created_at": "2026-01-01T00:00:00Z",
        "last_login": "2026-06-01T00:00:00Z",
    }


def _uid(request) -> str:
    """Pull the user id out of a /users/<id>/logins request URL."""
    return str(request.url).split("/users/")[1].split("/")[0]


@pytest.fixture
def no_retry_sleep(monkeypatch):
    """Make the shared retry decorator's backoff sleep zero seconds so retry tests run fast."""
    async def fake_sleep(_seconds):
        """Return immediately instead of sleeping."""
        return None

    monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)


class TestListUsersWithoutSis:
    async def test_flags_users_with_no_sis_id(self):
        """Users with a null or empty-string sis_user_id are candidates; others are not."""
        def handler(request):
            return httpx.Response(200, json=[
                _user(1, sis_user_id="SIS-1"),
                _user(2, sis_user_id=None),
                _user(3, sis_user_id=""),
            ])

        svc = _service_with_handler(handler)
        candidates, total, warning = await svc.list_users_without_sis()

        assert total == 3
        assert {u.id for u in candidates} == {2, 3}
        assert warning is False

    async def test_no_candidates_when_all_have_sis_id(self):
        """An account where everyone has an SIS ID yields no candidates and no warning."""
        def handler(request):
            return httpx.Response(200, json=[_user(1, sis_user_id="SIS-1")])

        svc = _service_with_handler(handler)
        candidates, total, warning = await svc.list_users_without_sis()
        assert candidates == []
        assert warning is False

    async def test_permission_warning_when_nobody_has_sis_id(self):
        """If not one scanned user has an SIS ID, the permission warning is raised."""
        def handler(request):
            return httpx.Response(200, json=[
                _user(1, sis_user_id=None), _user(2, sis_user_id=None),
            ])

        svc = _service_with_handler(handler)
        candidates, total, warning = await svc.list_users_without_sis()
        assert warning is True
        assert len(candidates) == 2

    async def test_no_warning_on_empty_account(self):
        """An empty account is not treated as a permission problem."""
        def handler(request):
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        candidates, total, warning = await svc.list_users_without_sis()
        assert total == 0
        assert warning is False  # empty account isn't a permission problem

    async def test_record_fields_mapped_correctly(self):
        """Canvas fields land on the matching UserRecord attributes."""
        def handler(request):
            return httpx.Response(200, json=[_user(5, sis_user_id=None, name="Jo Smith")])

        svc = _service_with_handler(handler)
        candidates, _, _ = await svc.list_users_without_sis()
        assert candidates[0].id == 5
        assert candidates[0].name == "Jo Smith"
        assert candidates[0].login_id == "user5"

    async def test_requests_account_users_with_email_and_last_login(self):
        """The scan hits the configured account's users endpoint and asks for email and last_login."""
        seen = []

        def handler(request):
            seen.append(request.url)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler, account_id=42)
        await svc.list_users_without_sis()

        assert seen[0].path == "/api/v1/accounts/42/users"
        assert seen[0].params.get_list("include[]") == ["last_login", "email"]
        assert seen[0].params["per_page"] == "100"

    async def test_follows_pagination_across_pages(self):
        """Users on every page are scanned, not just the first page."""
        def handler(request):
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200, json=[_user(1, sis_user_id="SIS-1"), _user(2)],
                    headers={"Link": f'<{BASE_URL}/api/v1/accounts/1/users?page=2&per_page=100>; rel="next"'},
                )
            return httpx.Response(200, json=[_user(3)])

        svc = _service_with_handler(handler)
        candidates, total, _ = await svc.list_users_without_sis()

        assert total == 3
        assert {u.id for u in candidates} == {2, 3}

    async def test_null_canvas_fields_become_empty_strings(self):
        """A user with null name/email/login fields still maps cleanly (nulls become '')."""
        def handler(request):
            return httpx.Response(200, json=[{
                "id": 7, "sis_user_id": None, "name": None, "sortable_name": None,
                "login_id": None, "email": None, "created_at": None, "last_login": None,
            }])

        svc = _service_with_handler(handler)
        candidates, _, _ = await svc.list_users_without_sis()

        row = candidates[0].to_row()
        assert row == {
            "id": 7, "name": "", "sortable_name": "", "login_id": "",
            "email": "", "created_at": "", "last_login": "",
        }

    async def test_unicode_names_preserved(self):
        """Non-ASCII names come through unchanged."""
        def handler(request):
            return httpx.Response(200, json=[_user(8, name="José Ñúñez", sortable_name="Ñúñez, José")])

        svc = _service_with_handler(handler)
        candidates, _, _ = await svc.list_users_without_sis()
        assert candidates[0].name == "José Ñúñez"
        assert candidates[0].sortable_name == "Ñúñez, José"

    async def test_account_scan_failure_propagates(self):
        """A 401 on the account user list is fatal: there is nothing to report without it."""
        from elearning_shared.exceptions import CanvasApiError

        def handler(request):
            return httpx.Response(401, json={"errors": [{"message": "Invalid access token."}]})

        svc = _service_with_handler(handler)
        with pytest.raises(CanvasApiError) as exc_info:
            await svc.list_users_without_sis()
        assert exc_info.value.status_code == 401


class TestVerifyViaLogins:
    async def test_confirms_candidate_with_no_sis_on_any_login(self):
        """A candidate whose logins all lack an SIS ID stays in the report."""
        def handler(request):
            return httpx.Response(200, json=[{"sis_user_id": None}])

        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(1, sis_user_id=None))]
        confirmed, unverified = await svc.verify_via_logins(candidates)
        assert len(confirmed) == 1
        assert unverified == []

    async def test_removes_candidate_with_sis_on_secondary_login(self):
        """The account-level list missed an SIS ID on a secondary pseudonym."""
        def handler(request):
            return httpx.Response(200, json=[
                {"sis_user_id": None}, {"sis_user_id": "SIS-HIDDEN"},
            ])

        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(1, sis_user_id=None))]
        confirmed, _ = await svc.verify_via_logins(candidates)
        assert confirmed == []

    async def test_empty_candidates_list(self):
        """No candidates means no requests and empty results."""
        def handler(request):
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        confirmed, unverified = await svc.verify_via_logins([])
        assert confirmed == []
        assert unverified == []

    async def test_multiple_candidates_independently_checked(self):
        """Each candidate's logins decide only that candidate's fate."""
        def handler(request):
            if _uid(request) == "1":
                return httpx.Response(200, json=[{"sis_user_id": None}])
            return httpx.Response(200, json=[{"sis_user_id": "SIS-2"}])

        svc = _service_with_handler(handler)
        candidates = [
            UserRecord.from_api(_user(1, sis_user_id=None)),
            UserRecord.from_api(_user(2, sis_user_id=None)),
        ]
        confirmed, _ = await svc.verify_via_logins(candidates)
        assert {u.id for u in confirmed} == {1}

    async def test_user_with_no_logins_is_confirmed(self):
        """A candidate with zero logins has no SIS ID anywhere, so stays in the report."""
        def handler(request):
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        confirmed, unverified = await svc.verify_via_logins([UserRecord.from_api(_user(1))])
        assert [u.id for u in confirmed] == [1]
        assert unverified == []

    async def test_forbidden_logins_lookup_keeps_user_as_unverified(self):
        """A 403 on one user's logins doesn't fail the batch; that user is kept and flagged unverified."""
        def handler(request):
            if _uid(request) == "2":
                return httpx.Response(403, json={"errors": [{"message": "user not authorized"}]})
            if _uid(request) == "3":
                return httpx.Response(200, json=[{"sis_user_id": "SIS-3"}])
            return httpx.Response(200, json=[{"sis_user_id": None}])

        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(i)) for i in (1, 2, 3)]
        confirmed, unverified = await svc.verify_via_logins(candidates)

        assert {u.id for u in confirmed} == {1, 2}
        assert [u.id for u in unverified] == [2]

    async def test_server_error_on_logins_keeps_user_as_unverified(self, no_retry_sleep):
        """A persistent 5xx (after retries) on one user's logins is reported, not fatal."""
        def handler(request):
            if _uid(request) == "2":
                return httpx.Response(503)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(i)) for i in (1, 2)]
        confirmed, unverified = await svc.verify_via_logins(candidates)

        assert {u.id for u in confirmed} == {1, 2}
        assert [u.id for u in unverified] == [2]

    async def test_network_timeout_on_logins_keeps_user_as_unverified(self, no_retry_sleep):
        """A transport error that survives retries on one user is reported, not fatal."""
        def handler(request):
            if _uid(request) == "1":
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(i)) for i in (1, 2)]
        confirmed, unverified = await svc.verify_via_logins(candidates)

        assert {u.id for u in confirmed} == {1, 2}
        assert [u.id for u in unverified] == [1]

    async def test_on_progress_called_once_per_candidate(self):
        """The progress callback fires after every candidate, ending at (total, total)."""
        def handler(request):
            return httpx.Response(200, json=[])

        calls = []
        svc = _service_with_handler(handler)
        candidates = [UserRecord.from_api(_user(i)) for i in (1, 2, 3)]
        await svc.verify_via_logins(candidates, on_progress=lambda c, t: calls.append((c, t)))

        assert calls == [(1, 3), (2, 3), (3, 3)]

    async def test_on_progress_counts_failed_lookups(self):
        """A failed lookup still advances progress so the bar reaches 100%."""
        def handler(request):
            return httpx.Response(404)

        calls = []
        svc = _service_with_handler(handler)
        await svc.verify_via_logins(
            [UserRecord.from_api(_user(1))], on_progress=lambda c, t: calls.append((c, t)),
        )
        assert calls == [(1, 1)]
