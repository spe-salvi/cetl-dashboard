"""Tests for /api/whoami and the get_current_user dependency."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import app


class TestWhoAmI:
    def test_reports_header_user(self):
        """The name IIS puts in X-Remote-User comes back as-is."""
        client = TestClient(app)
        response = client.get("/api/whoami", headers={"X-Remote-User": "EXAMPLE\\jdoe"})
        assert response.status_code == 200
        assert response.json() == {"user": "EXAMPLE\\jdoe"}

    def test_no_header_is_null(self):
        """Without IIS in front (local development) there is no user."""
        client = TestClient(app)
        response = client.get("/api/whoami")
        assert response.status_code == 200
        assert response.json() == {"user": None}

    def test_blank_header_is_null(self):
        """A blank value counts as no user."""
        client = TestClient(app)
        response = client.get("/api/whoami", headers={"X-Remote-User": "  "})
        assert response.json() == {"user": None}

    def test_surrounding_whitespace_is_trimmed(self):
        client = TestClient(app)
        response = client.get("/api/whoami", headers={"X-Remote-User": " jdoe@example.edu "})
        assert response.json() == {"user": "jdoe@example.edu"}
