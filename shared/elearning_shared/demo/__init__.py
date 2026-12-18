"""
Demo mode: run the whole dashboard against a fake Canvas.

Set ``DEMO_MODE=1`` (in the environment or ``.env``) and every tool that
uses the shared ``CanvasClient`` talks to ``FakeCanvas``, an in-memory
Canvas built from a generated university (``world.World``). No token,
no network, no real data. Tools that change Canvas (Publish Courses,
Delete Inactive Enrollments, the portfolio tools, Upload Blank
Submissions) change the fake instead, and a restart resets it.

How it plugs in (three small hooks, nothing tool-specific):

- ``elearning_shared.config`` calls ``apply_demo_env()`` after loading
  ``.env``. It overwrites the Canvas URL, token and account ID with demo
  values, so a real token in ``.env`` can never be used by mistake, and
  points the data folder at ``.demo-data/`` so demo files never mix with
  real ones.
- ``CanvasClient`` and the app's shared ``httpx`` client are built with
  ``http_client()``, whose transport is the fake.
- ``api.main`` rejects runs of the tools in ``UNAVAILABLE`` (they sign in
  to Canvas's web pages with a real browser, which a fake can't serve).

The Accommodations Audit reads New Quiz accommodations from the New Quiz
LTI service through a browser login; in demo mode it uses
``DemoParticipantSource`` instead (``tools/accommodations_audit``).
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx

DEMO_BASE_URL = "https://canvas.demo.test"
DEMO_TOKEN = "demo-token"  # noqa: S105 - not a secret; the fake accepts anything
DEMO_ACCOUNT_ID = "1"
DEMO_ZIP_PASSWORD = "demo"  # noqa: S105 - shown to demo visitors on purpose

# Tools that can't run in demo mode, and why (shown on their pages).
UNAVAILABLE: dict[str, str] = {
    "gradebook_export": (
        "Gradebook Export signs in to Canvas's web pages with a real browser to download "
        "gradebook CSVs, which the demo's fake Canvas can't serve."
    ),
    "teacher_activity_report": (
        "Teacher Activity Report reads Canvas's teacher-activity web page through a signed-in "
        "browser session, which the demo's fake Canvas can't serve."
    ),
    "catechism_assessment": (
        "Catechism Assessment checks and updates blueprint courses, their sync history and "
        "the exams' lock dates, which the demo's fake Canvas doesn't model yet."
    ),
}

# Parts of a tool that can't run in demo mode, by POST path, and why
# (the rest of the tool works; the reason comes back as the error).
UNAVAILABLE_ACTIONS: dict[str, str] = {
    "/api/respondus_settings/plan": (
        "Respondus Settings' Update copies the guides and practice quizzes from a source "
        "course, which the demo's fake Canvas doesn't have. The Audit works."
    ),
}

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_DATA_DIR = _REPO_ROOT / ".demo-data"

_fake = None


def is_demo() -> bool:
    """True when ``DEMO_MODE`` is set to 1 / true / yes / on."""
    return os.environ.get("DEMO_MODE", "").strip().lower() in ("1", "true", "yes", "on")


def apply_demo_env() -> None:
    """Force demo Canvas settings and a separate data folder. Called by ``config`` at import."""
    if not is_demo():
        return
    os.environ.pop("CANVAS_ENV", None)
    os.environ["CANVAS_BASE_URL"] = DEMO_BASE_URL
    os.environ["CANVAS_TOKEN"] = DEMO_TOKEN
    os.environ["CANVAS_ACCOUNT_ID"] = DEMO_ACCOUNT_ID
    for tier in ("BETA", "TEST", "PROD"):
        os.environ[f"CANVAS_BASE_URL_{tier}"] = DEMO_BASE_URL
        os.environ[f"CANVAS_TOKEN_{tier}"] = DEMO_TOKEN
    os.environ["CETL_DATA_DIR"] = str(DEMO_DATA_DIR)
    # Course Content Downloader encrypts its ZIP with this; the demo's is "demo".
    os.environ["ZIP_PASSWORD"] = DEMO_ZIP_PASSWORD
    # Per-item overrides could point the demo at real (student) data files.
    for key in ("CACHE_PATH", "LOG_DIR", "ACCOMMODATIONS_AUDIT_DATA_PATH",
                "GK_ACTIVITY_DATA_PATH", "LPI_MANAGEMENT_DATA_PATH"):
        os.environ.pop(key, None)


def get_fake_canvas():
    """The one ``FakeCanvas`` for this process (built on first use)."""
    global _fake
    if _fake is None:
        from elearning_shared.demo.fake_canvas import FakeCanvas
        _fake = FakeCanvas()
    return _fake


def reset() -> None:
    """Throw away the fake Canvas, so the next request rebuilds it from scratch."""
    global _fake
    _fake = None


def http_client(**kwargs) -> httpx.AsyncClient:
    """An ``httpx.AsyncClient`` whose every request is answered by the fake Canvas."""
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda request: get_fake_canvas().handle(request)), **kwargs)
