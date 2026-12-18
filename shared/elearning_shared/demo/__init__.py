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
    "/api/directory/sync": (
        "The demo's AD group is made up, so there is no directory to read; its members are "
        "already loaded."
    ),
}

# Who every demo visitor is signed in as (there is no IIS in front to say),
# and the made-up AD group the Permissions page shows. The visitor is a
# bootstrap admin, so the Permissions and Activity pages are on show and
# nobody can lock themselves out.
DEMO_USER = "DEMO\\visitor"
DEMO_AD_GROUP = "DEMO\\Dashboard Users"

# Made-up staff for the Permissions page: (sign-in name, display name, role ids).
DEMO_PEOPLE = [
    ("DEMO\\visitor", "Demo Visitor", ["instructional-technologist"]),
    ("DEMO\\mrivera", "Maria Rivera", ["assistant-dean"]),
    ("DEMO\\tokafor", "Tobi Okafor", ["dean"]),
    ("DEMO\\lchen", "Lena Chen", ["instructional-designer"]),
    ("DEMO\\jbrooks", "Jordan Brooks", ["instructional-designer"]),
    ("DEMO\\spatel", "Sam Patel", ["online-academic-advisor"]),
]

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
                "GK_ACTIVITY_DATA_PATH", "LPI_MANAGEMENT_DATA_PATH",
                "ACTIVITY_DB_PATH", "PERMISSIONS_PATH"):
        os.environ.pop(key, None)
    os.environ["DASHBOARD_ADMINS"] = DEMO_USER
    os.environ["DASHBOARD_AD_GROUP"] = DEMO_AD_GROUP


def seed_people(permissions_path: Path, default_roles: dict) -> None:
    """
    Start the Permissions page over with the made-up staff: the office's
    roles with ``DEMO_PEOPLE`` in them (not enforced), and the AD group's
    members beside it. Called at every demo start, so a visitor's changes
    last until the next restart, like the rest of the demo.
    """
    import copy
    import json
    from datetime import datetime, timezone

    folder = permissions_path.parent
    if DEMO_DATA_DIR.resolve() not in folder.resolve().parents:
        return  # only ever the demo's own files
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        "revision": 1,
        "enforced": False,
        "roles": copy.deepcopy(default_roles),
        "users": {name.lower(): {"name": name, "roles": roles} for name, _, roles in DEMO_PEOPLE},
    }
    permissions_path.write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")
    members = sorted(({"name": n, "display_name": d} for n, d, _ in DEMO_PEOPLE),
                     key=lambda m: m["display_name"].lower())
    (folder / "directory.json").write_text(json.dumps({
        "group": DEMO_AD_GROUP,
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "members": members,
    }, indent=2), encoding="utf-8")


class DemoUserMiddleware:
    """
    ASGI middleware: in demo mode, every request comes from ``DEMO_USER``,
    as if IIS had signed the visitor in (any ``X-Remote-User`` sent is
    replaced). Outside demo mode it does nothing.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and is_demo():
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"x-remote-user"]
            headers.append((b"x-remote-user", DEMO_USER.encode()))
            scope = {**scope, "headers": headers}
        await self.app(scope, receive, send)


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
