"""
Serve the built React app from FastAPI (single-service hosting).

In production on the campus server, IIS serves ``frontend/dist`` and only
forwards ``/api`` to this backend, so this module is not used there. A
host that runs one process (the Render demo, see ``render.yaml``) sets
``SERVE_FRONTEND`` to the built folder (or to ``1`` for the default
``frontend/dist``), and the backend serves the pages too:

- a real file under the build folder (``/assets/...``, ``/favicon.svg``)
  is served as is;
- any other non-API path gets ``index.html``, so the React router can
  handle deep links like ``/accommodations_audit`` and a browser refresh.

``/api/...``, ``/health`` and ``/docs`` are registered before this
catch-all, so they always win; an unknown ``/api/...`` path still 404s.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

_DEFAULT_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def frontend_dist() -> Path | None:
    """The build folder to serve, from ``SERVE_FRONTEND``; None when unset."""
    raw = os.environ.get("SERVE_FRONTEND", "").strip()
    if not raw or raw.lower() in ("0", "false", "no", "off"):
        return None
    return _DEFAULT_DIST if raw.lower() in ("1", "true", "yes", "on") else Path(raw)


def mount_frontend(app: FastAPI, dist: Path) -> None:
    """Add the catch-all route that serves ``dist``. Call after every API router is included."""
    dist = dist.resolve()
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError(f"SERVE_FRONTEND is set but {index} doesn't exist; run `npm run build` first.")

    @app.get("/{path:path}", include_in_schema=False)
    async def serve_frontend(path: str) -> FileResponse:
        """A built file if one matches, else the app's index.html (client-side routing)."""
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist in candidate.parents:
            # Hashed bundle names never change content, so they can be cached for good.
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
