"""Tests for the app lifespan (startup sets state, shutdown cleans up) and the shared dependency providers."""

from __future__ import annotations

import httpx
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from api.dependencies import get_canvas
from api.main import app
from elearning_shared.cache import SqliteCache
from elearning_shared.clients import CanvasClient
from elearning_shared.jobs import JobRegistry


class TestLifespan:
    def test_startup_populates_app_state(self, tmp_path, monkeypatch):
        """Startup puts the cache, httpx client and job registry on app.state; Canvas stays unbuilt."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("CACHE_PATH", str(tmp_path / "test_cache.db"))

        with TestClient(app):
            assert isinstance(app.state.cache, SqliteCache)
            assert isinstance(app.state.http, httpx.AsyncClient)
            assert isinstance(app.state.jobs, JobRegistry)
            assert app.state.canvas is None  # lazy — untouched by shell

    def test_health_works_during_lifespan(self, tmp_path, monkeypatch):
        """/health answers while the full lifespan is running."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("CACHE_PATH", str(tmp_path / "test_cache.db"))

        with TestClient(app) as client:
            response = client.get("/health")
            assert response.status_code == 200

    def test_cache_file_created_on_first_write(self, tmp_path, monkeypatch):
        """The cache file materializes when an endpoint first touches the DB."""
        monkeypatch.chdir(tmp_path)
        cache_path = tmp_path / "test_cache.db"
        monkeypatch.setenv("CACHE_PATH", str(cache_path))

        with TestClient(app) as client:
            # Hit the stats endpoint — this forces a real query, which
            # opens the connection and creates the DB file.
            response = client.get("/api/cache/stats")
            assert response.status_code == 200

        assert cache_path.exists()

    def test_shutdown_closes_http_client(self, tmp_path, monkeypatch):
        """Leaving the lifespan closes the shared httpx client."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("CACHE_PATH", str(tmp_path / "test_cache.db"))

        with TestClient(app):
            http = app.state.http
            assert not http.is_closed

        # After exiting the context, shutdown ran.
        assert http.is_closed

    def test_startup_clears_leftover_temp_folders(self, tmp_path, monkeypatch):
        """With CETL_DATA_DIR set, job folders left in <root>/tmp by a previous run are removed at startup."""
        monkeypatch.setenv("CETL_DATA_DIR", str(tmp_path / "data"))
        leftover = tmp_path / "data" / "tmp" / "dcc_old"
        leftover.mkdir(parents=True)
        (leftover / "course.imscc").write_bytes(b"x")

        with TestClient(app):
            assert not leftover.exists()


@pytest.fixture
def canvas_env(monkeypatch):
    """Plain (non-CANVAS_ENV) Canvas credentials, isolated from any real .env values."""
    monkeypatch.delenv("CANVAS_ENV", raising=False)
    monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.test/")
    monkeypatch.setenv("CANVAS_TOKEN", "test-token")
    return monkeypatch


@pytest.fixture
def canvas_probe_route():
    """Temporarily add a route that depends on get_canvas, removed again after the test."""

    @app.get("/_test_canvas_probe")
    async def _probe(canvas: CanvasClient = Depends(get_canvas)):
        return {"id": id(canvas), "base_url": canvas.base_url}

    yield "/_test_canvas_probe"
    app.router.routes = [
        r for r in app.router.routes if getattr(r, "path", None) != "/_test_canvas_probe"
    ]


class TestGetCanvas:
    def test_built_on_first_use_and_reused(self, canvas_env, canvas_probe_route):
        """get_canvas builds one CanvasClient on first use and hands the same one to later requests."""
        with TestClient(app) as client:
            first = client.get(canvas_probe_route).json()
            second = client.get(canvas_probe_route).json()

            assert first["id"] == second["id"]
            assert first["base_url"] == "https://canvas.test"
            assert isinstance(app.state.canvas, CanvasClient)

    def test_shares_app_connection_pool(self, canvas_env, canvas_probe_route):
        """The lazily built client borrows the lifespan's httpx client rather than opening its own."""
        with TestClient(app) as client:
            client.get(canvas_probe_route)
            assert app.state.canvas.http_client is app.state.http

    def test_missing_credentials_return_503(self, monkeypatch, canvas_probe_route):
        """With CANVAS_BASE_URL unset, a Canvas-backed route answers 503 naming the variable."""
        monkeypatch.delenv("CANVAS_ENV", raising=False)
        monkeypatch.delenv("CANVAS_BASE_URL", raising=False)
        monkeypatch.setenv("CANVAS_TOKEN", "test-token")

        with TestClient(app) as client:
            response = client.get(canvas_probe_route)
            assert response.status_code == 503
            assert "CANVAS_BASE_URL" in response.json()["detail"]
            assert client.get("/health").status_code == 200


class TestConfigErrorHandler:
    """Missing Canvas env vars → 503, not 500."""

    def test_config_error_returns_503(self, monkeypatch):
        """A route that raises ConfigError gets mapped to 503 with the error named in the payload."""
        from elearning_shared.exceptions import ConfigError

        # Register a stub route on the real app that raises ConfigError.
        # (Route added at test time, cleared after — no persistence.)
        @app.get("/_test_config_error")
        async def _boom():
            raise ConfigError("Missing required environment variable: 'FOO'.")

        try:
            client = TestClient(app)
            response = client.get("/_test_config_error")
            assert response.status_code == 503
            payload = response.json()
            assert payload["error"] == "ConfigError"
            assert "FOO" in payload["detail"]
        finally:
            # Remove the test route so other tests don't see it.
            app.router.routes = [
                r for r in app.router.routes
                if getattr(r, "path", None) != "/_test_config_error"
            ]
