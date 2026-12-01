"""Tests for the shared GET /api/terms endpoint behind the frontend term picker."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas
from api.main import app
from api.routes.terms import sort_newest_first
from elearning_shared.clients.canvas_client import CanvasClient


def _canvas_returning(payload, seen=None):
    """A real CanvasClient over a mock transport that answers every request with ``payload``."""
    def handler(request):
        """Record the request path and return the canned JSON."""
        if seen is not None:
            seen.append(request.url.path)
        return httpx.Response(200, json=payload)

    return CanvasClient(
        base_url="https://canvas.test", token="tok",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


@pytest.fixture
def client():
    """TestClient that runs the app lifespan."""
    with TestClient(app) as c:
        yield c


class TestListTerms:
    def test_returns_terms_newest_first(self, client):
        """Terms come back as id/name/start/end, newest start date first, undated last."""
        seen: list[str] = []
        canvas = _canvas_returning({"enrollment_terms": [
            {"id": 1, "name": "Default Term"},
            {"id": 120, "name": "Fall 2026", "start_at": "2026-08-20T00:00:00Z"},
            {"id": 122, "name": "Spring 2027", "start_at": "2027-01-10T00:00:00Z"},
        ]}, seen)
        app.dependency_overrides[get_canvas] = lambda: canvas

        response = client.get("/api/terms")
        assert response.status_code == 200
        assert [t["name"] for t in response.json()] == ["Spring 2027", "Fall 2026", "Default Term"]
        assert response.json()[0] == {
            "id": 122, "name": "Spring 2027", "start_at": "2027-01-10T00:00:00Z", "end_at": None,
        }
        assert seen == ["/api/v1/accounts/1/terms"]

    def test_account_id_overrides_default(self, client):
        """?account_id= lists that account's terms instead of CANVAS_ACCOUNT_ID's."""
        seen: list[str] = []
        app.dependency_overrides[get_canvas] = lambda: _canvas_returning([], seen)

        assert client.get("/api/terms?account_id=55").status_code == 200
        assert seen == ["/api/v1/accounts/55/terms"]

    def test_nameless_term_falls_back_to_id(self, client):
        """A term with no name is labelled with its id so the picker isn't blank."""
        app.dependency_overrides[get_canvas] = lambda: _canvas_returning([{"id": 9, "name": ""}])

        assert client.get("/api/terms").json()[0]["name"] == "9"

    def test_non_numeric_account_id_is_422(self, client):
        """A non-numeric account id is rejected before Canvas is called."""
        app.dependency_overrides[get_canvas] = lambda: _canvas_returning([])

        assert client.get("/api/terms?account_id=abc").status_code == 422


class TestSortNewestFirst:
    def test_same_start_date_breaks_tie_by_id(self):
        """Two terms starting the same day: the higher id (created later) comes first."""
        terms = [
            {"id": 5, "start_at": "2026-01-01T00:00:00Z"},
            {"id": 7, "start_at": "2026-01-01T00:00:00Z"},
        ]
        assert [t["id"] for t in sort_newest_first(terms)] == [7, 5]

    def test_undated_terms_go_last_in_id_order(self):
        """Terms with no start date sort after dated ones, lowest id first."""
        terms = [{"id": 3}, {"id": 2, "start_at": "2025-01-01T00:00:00Z"}, {"id": 1}]
        assert [t["id"] for t in sort_newest_first(terms)] == [2, 1, 3]
