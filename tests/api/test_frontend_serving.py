"""
Single-service hosting (api/frontend.py): with SERVE_FRONTEND set, the
backend serves the built React app, deep links fall back to index.html,
and API routes are never shadowed. Also the demo's upload size cap.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import frontend


@pytest.fixture
def dist(tmp_path):
    """A minimal build folder: index.html, one hashed asset, one top-level file."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log('app')", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path.parent / "secret.txt").write_text("outside the build", encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(dist):
    """An app with one API route, then the frontend catch-all (the order api.main uses)."""
    app = FastAPI()

    @app.get("/api/ping")
    async def ping():
        return {"ok": True}

    @app.get("/api/missing-on-purpose")
    async def missing():
        raise HTTPException(status_code=404)

    frontend.mount_frontend(app, dist)
    return TestClient(app)


def test_root_and_deep_links_get_index_html(client):
    for path in ("/", "/accommodations_audit", "/publish_courses/anything"):
        r = client.get(path)
        assert r.status_code == 200
        assert "id=root" in r.text
        assert r.headers["cache-control"] == "no-cache"


def test_built_files_are_served_and_assets_cached(client):
    r = client.get("/assets/index-abc123.js")
    assert r.status_code == 200 and "console.log" in r.text
    assert "immutable" in r.headers["cache-control"]
    assert client.get("/favicon.svg").text == "<svg/>"


def test_api_routes_win_and_unknown_api_paths_404(client):
    assert client.get("/api/ping").json() == {"ok": True}
    assert client.get("/api/no-such-route").status_code == 404
    assert client.get("/api").status_code == 404


def test_paths_cannot_escape_the_build_folder(client):
    r = client.get("/..%2Fsecret.txt")
    assert "outside the build" not in r.text


def test_missing_build_fails_loudly(tmp_path):
    with pytest.raises(RuntimeError, match="npm run build"):
        frontend.mount_frontend(FastAPI(), tmp_path)


@pytest.mark.parametrize("value,expected", [
    ("", None), ("0", None), ("off", None), ("1", frontend._DEFAULT_DIST), ("true", frontend._DEFAULT_DIST),
])
def test_serve_frontend_setting(monkeypatch, value, expected):
    monkeypatch.setenv("SERVE_FRONTEND", value)
    assert frontend.frontend_dist() == expected


def test_serve_frontend_accepts_a_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("SERVE_FRONTEND", str(tmp_path))
    assert frontend.frontend_dist() == tmp_path


def test_demo_rejects_oversized_uploads(monkeypatch):
    """A public demo turns away uploads over the cap before any tool reads them."""
    from api import main
    monkeypatch.setenv("DEMO_MODE", "1")
    c = TestClient(main.app)   # no `with`: the middleware answers before startup matters
    r = c.post("/api/pdf_to_docx/convert", content=b"x",
               headers={"content-length": str(main.DEMO_MAX_UPLOAD_BYTES + 1), "content-type": "application/pdf"})
    assert r.status_code == 413
    assert "10 MB" in r.json()["detail"]
