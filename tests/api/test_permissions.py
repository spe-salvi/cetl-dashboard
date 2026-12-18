"""Tests for per-tool permissions (api.permissions) and /api/me, /api/permissions."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.main import TOOL_SLUGS, app
from api.permissions import (
    DEFAULT_ROLES,
    InvalidPermissions,
    PermissionsConflict,
    PermissionStore,
    bootstrap_admins_from_env,
)

ADMIN = "EXAMPLE\\JAdmin"
STAFF = "EXAMPLE\\jdoe"
TOOLS = ["canvas_tab_auditor", "delete_inactive", "publish_courses"]


def as_user(name):
    return {"X-Remote-User": name}


def make_store(tmp_path, admins=(ADMIN,)):
    return PermissionStore(tmp_path / "permissions.json", tools=TOOLS, bootstrap_admins=list(admins))


def doc(store, **changes):
    """The store's current document with ``changes`` applied (what the page would send)."""
    d = store.document()
    d.update(changes)
    return d


REPORTS = {"reports": {"name": "Reports", "tools": ["canvas_tab_auditor"]}}


# ---------------------------------------------------------------------------
# PermissionStore
# ---------------------------------------------------------------------------

class TestStore:
    def test_starts_off_and_empty(self, tmp_path):
        store = make_store(tmp_path)
        assert store.document() == {"revision": 0, "enforced": False, "roles": {}, "users": {}}
        assert store.can_use(None, "delete_inactive")  # not enforced: everyone, everything

    def test_bootstrap_admins_match_ignoring_case(self, tmp_path):
        store = make_store(tmp_path)
        assert store.is_admin("example\\jadmin")
        assert not store.is_admin(STAFF)
        assert not store.is_admin(None)

    def test_unlisted_people_get_nothing_once_enforced(self, tmp_path):
        store = make_store(tmp_path)
        store.save(doc(store, enforced=True), by=ADMIN)
        assert store.allowed_tools(STAFF) == []
        assert not store.can_use(STAFF, "canvas_tab_auditor")
        assert not store.can_use(None, "canvas_tab_auditor")
        assert store.can_use(ADMIN, "delete_inactive")

    def test_roles_grant_their_tools(self, tmp_path):
        store = make_store(tmp_path)
        store.save(doc(store, enforced=True, roles={
            **REPORTS,
            "changes": {"name": "Canvas changes", "tools": ["publish_courses"]},
        }, users={"x": {"name": STAFF, "roles": ["reports", "changes"]}}), by=ADMIN)
        assert store.allowed_tools("EXAMPLE\\JDOE") == ["canvas_tab_auditor", "publish_courses"]
        assert not store.can_use(STAFF, "delete_inactive")

    def test_admin_role_grants_everything(self, tmp_path):
        store = make_store(tmp_path)
        store.save(doc(store, enforced=True,
                       roles={"admins": {"name": "Admins", "tools": [], "admin": True}},
                       users={"x": {"name": STAFF, "roles": ["admins"]}}), by=ADMIN)
        assert store.is_admin(STAFF)
        assert store.allowed_tools(STAFF) == sorted(TOOLS)

    def test_saved_to_disk_and_reloaded(self, tmp_path):
        store = make_store(tmp_path)
        store.save(doc(store, enforced=True, roles=REPORTS,
                       users={"x": {"name": STAFF, "roles": ["reports"]}}), by=ADMIN)
        again = make_store(tmp_path)
        assert again.document() == store.document()
        assert again.document()["revision"] == 1
        assert again.document()["users"] == {"example\\jdoe": {"name": STAFF, "roles": ["reports"]}}

    def test_tool_removed_from_dashboard_is_dropped_on_load(self, tmp_path):
        (tmp_path / "permissions.json").write_text(json.dumps({
            "revision": 3, "enforced": True,
            "roles": {"r": {"name": "R", "tools": ["canvas_tab_auditor", "retired_tool"]}},
            "users": {},
        }))
        assert make_store(tmp_path).document()["roles"]["r"]["tools"] == ["canvas_tab_auditor"]

    def test_unreadable_file_means_permissions_off(self, tmp_path):
        (tmp_path / "permissions.json").write_text("{ not json")
        store = make_store(tmp_path)
        assert not store.enforced
        assert store.can_use(STAFF, "delete_inactive")

    def test_stale_revision_is_a_conflict(self, tmp_path):
        store = make_store(tmp_path)
        opened = store.document()
        store.save(doc(store, roles=REPORTS), by=ADMIN)
        with pytest.raises(PermissionsConflict):
            store.save(opened, by=ADMIN)

    @pytest.mark.parametrize("roles, users, message", [
        ({"Bad Id": {"name": "x"}}, {}, "lower-case"),
        ({"r": {"name": " "}}, {}, "needs a name"),
        ({"r": {"name": "R", "tools": ["nope"]}}, {}, "unknown tools: nope"),
        ({}, {"x": {"name": STAFF, "roles": ["ghost"]}}, "don't exist: ghost"),
        ({}, {"a": {"name": STAFF}, "b": {"name": "example\\JDOE"}}, "listed twice"),
        ({"a": {"name": "A", "tools": ["publish_courses"]},
          "b": {"name": "B", "tools": ["publish_courses"]}}, {}, "can belong to one role"),
    ])
    def test_invalid_saves_are_refused(self, tmp_path, roles, users, message):
        store = make_store(tmp_path)
        with pytest.raises(InvalidPermissions, match=message):
            store.save(doc(store, roles=roles, users=users), by=ADMIN)
        assert store.document()["revision"] == 0  # nothing saved

    def test_cannot_remove_own_admin_access(self, tmp_path):
        store = make_store(tmp_path, admins=())
        admins = {"admins": {"name": "Admins", "tools": [], "admin": True}}
        # Only possible to save at all when you're an admin afterwards.
        store.save(doc(store, roles=admins, users={"x": {"name": STAFF, "roles": ["admins"]}}), by=STAFF)
        with pytest.raises(InvalidPermissions, match="your own admin access"):
            store.save(doc(store, users={"x": {"name": STAFF, "roles": []}}), by=STAFF)

    def test_display_roles_list_each_tool_once_by_name(self, tmp_path):
        store = make_store(tmp_path)
        store.save(doc(store, roles={
            "z": {"name": "Zeta", "tools": ["delete_inactive"]},
            "a": {"name": "Alpha", "tools": ["canvas_tab_auditor"], "admin": True},
        }), by=ADMIN)
        assert store.display_roles() == [
            {"id": "a", "name": "Alpha", "admin": True, "tools": ["canvas_tab_auditor"]},
            {"id": "z", "name": "Zeta", "admin": False, "tools": ["delete_inactive"]},
        ]

    def test_file_with_a_tool_in_two_roles_still_loads(self, tmp_path):
        """Saved before the one-role rule: access unchanged, shown under the non-admin role."""
        (tmp_path / "permissions.json").write_text(json.dumps({
            "revision": 2, "enforced": True,
            "roles": {
                "it": {"name": "Instructional Technologist", "admin": True, "tools": ["canvas_tab_auditor"]},
                "id": {"name": "Instructional Designer", "tools": ["canvas_tab_auditor"]},
            },
            "users": {"x": {"name": STAFF, "roles": ["id"]}},
        }))
        store = make_store(tmp_path)
        assert store.can_use(STAFF, "canvas_tab_auditor")
        shown = {r["id"]: r["tools"] for r in store.display_roles()}
        assert shown == {"it": [], "id": ["canvas_tab_auditor"]}

    def test_bootstrap_admins_from_env(self, monkeypatch):
        monkeypatch.setenv("DASHBOARD_ADMINS", " EXAMPLE\\a ; EXAMPLE\\b,,")
        assert bootstrap_admins_from_env() == ["EXAMPLE\\a", "EXAMPLE\\b"]
        monkeypatch.delenv("DASHBOARD_ADMINS")
        assert bootstrap_admins_from_env() == []


class TestDefaultRoles:
    def test_every_tool_belongs_to_a_role_and_all_are_real(self):
        granted = [t for role in DEFAULT_ROLES.values() for t in role["tools"]]
        assert sorted(set(granted)) == sorted(TOOL_SLUGS)
        assert len(granted) == len(set(granted))  # each tool in exactly one role

    def test_office_roles(self):
        names = {role_id: role["name"] for role_id, role in DEFAULT_ROLES.items()}
        assert names == {
            "assistant-dean": "Assistant Dean",
            "dean": "Dean",
            "instructional-designer": "Instructional Designer",
            "instructional-technologist": "Instructional Technologist",
            "online-academic-advisor": "Online Academic Advisor",
            "swop": "SWOP",
        }
        assert [r for r, role in DEFAULT_ROLES.items() if role.get("admin")] == ["instructional-technologist"]
        assert DEFAULT_ROLES["swop"]["tools"] == []
        assert DEFAULT_ROLES["dean"]["tools"] == ["portfolio_copy"]

    def test_used_only_when_nothing_is_saved(self, tmp_path):
        store = PermissionStore(tmp_path / "p.json", tools=TOOL_SLUGS, bootstrap_admins=[ADMIN],
                                default_roles=DEFAULT_ROLES)
        first = store.document()
        assert set(first["roles"]) == set(DEFAULT_ROLES)
        assert first["roles"]["instructional-technologist"]["admin"] is True
        assert first["users"] == {} and first["enforced"] is False and first["revision"] == 0
        assert not (tmp_path / "p.json").exists()  # nothing written until a save

        store.save(doc(store, roles={"dean": first["roles"]["dean"]}), by=ADMIN)
        reopened = PermissionStore(tmp_path / "p.json", tools=TOOL_SLUGS, bootstrap_admins=[ADMIN],
                                   default_roles=DEFAULT_ROLES)
        assert list(reopened.document()["roles"]) == ["dean"]  # the saved file wins


# ---------------------------------------------------------------------------
# Through the real app
# ---------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("DASHBOARD_ADMINS", ADMIN)
    with TestClient(app) as c:
        yield c


def enforce(client, roles=None, users=None):
    """Save permissions as the bootstrap admin, enforced."""
    current = client.get("/api/permissions", headers=as_user(ADMIN)).json()
    body = {"revision": current["revision"], "enforced": True,
            "roles": roles or {}, "users": users or {}}
    response = client.put("/api/permissions", json=body, headers=as_user(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


# An unknown job id: 404 from the tool when allowed, 403 before it when not.
TAB_AUDIT = "/api/canvas_tab_auditor/00000000-0000-0000-0000-000000000000"
DELETE_INACTIVE = "/api/delete_inactive/00000000-0000-0000-0000-000000000000"


class TestRoutes:
    def test_every_mounted_tool_is_known(self):
        assert len(TOOL_SLUGS) == 20
        assert "delete_inactive" in TOOL_SLUGS

    def test_before_enforcement_everything_is_open(self, client):
        assert client.get(TAB_AUDIT).status_code == 404
        assert client.get("/api/activity").status_code == 200
        me = client.get("/api/me", headers=as_user(STAFF)).json()
        assert {k: me[k] for k in ("user", "admin", "enforced", "tools")} == {
            "user": STAFF, "admin": False, "enforced": False, "tools": None}
        # The office roles, for grouping the home page, each tool under one.
        assert {r["name"] for r in me["roles"]} >= {"Instructional Designer", "SWOP"}
        listed = [t for r in me["roles"] for t in r["tools"]]
        assert sorted(listed) == sorted(TOOL_SLUGS)

    def test_permissions_page_is_admins_only(self, client):
        assert client.get("/api/permissions", headers=as_user(STAFF)).status_code == 403
        data = client.get("/api/permissions", headers=as_user(ADMIN)).json()
        assert data["bootstrap_admins"] == [ADMIN]
        assert data["tools"] == sorted(TOOL_SLUGS)
        assert set(data["roles"]) == set(DEFAULT_ROLES)  # the office roles, ready to assign

    def test_without_any_admin_the_error_says_how_to_add_one(self, monkeypatch):
        monkeypatch.delenv("DASHBOARD_ADMINS", raising=False)
        with TestClient(app) as c:
            response = c.get("/api/permissions", headers=as_user(STAFF))
        assert response.status_code == 403
        assert "DASHBOARD_ADMINS" in response.json()["detail"]

    def test_enforced_roles_decide_tool_access(self, client):
        enforce(client, roles=REPORTS, users={"x": {"name": STAFF, "roles": ["reports"]}})

        assert client.get(TAB_AUDIT, headers=as_user(STAFF)).status_code == 404
        refused = client.get(DELETE_INACTIVE, headers=as_user(STAFF))
        assert refused.status_code == 403
        assert "don't have access" in refused.json()["detail"]
        assert client.post("/api/delete_inactive", json={}, headers=as_user(STAFF)).status_code == 403
        assert client.get(TAB_AUDIT).status_code == 403  # no signed-in user
        assert client.get(DELETE_INACTIVE, headers=as_user(ADMIN)).status_code == 404

        assert client.get("/api/me", headers=as_user(STAFF)).json() == {
            "user": STAFF, "admin": False, "enforced": True, "tools": ["canvas_tab_auditor"],
            "roles": [{"id": "reports", "name": "Reports", "admin": False, "tools": ["canvas_tab_auditor"]}]}
        assert client.get("/api/me", headers=as_user(ADMIN)).json()["tools"] is None

    def test_enforced_activity_is_admins_only(self, client):
        enforce(client)
        assert client.get("/api/activity", headers=as_user(STAFF)).status_code == 403
        assert client.get("/api/activity/export", headers=as_user(STAFF)).status_code == 403
        assert client.get("/api/activity", headers=as_user(ADMIN)).status_code == 200

    def test_shared_routes_stay_open(self, client):
        enforce(client)
        assert client.get("/api/whoami", headers=as_user(STAFF)).status_code == 200
        assert client.get("/api/cache/stats", headers=as_user(STAFF)).status_code == 200

    def test_clearing_the_cache_is_admins_only_once_enforced(self, client):
        assert client.post("/api/cache/invalidate/courses", headers=as_user(STAFF)).status_code == 200
        enforce(client)
        refused = client.post("/api/cache/invalidate/courses", headers=as_user(STAFF))
        assert refused.status_code == 403
        assert "admins" in refused.json()["detail"]
        assert client.post("/api/cache/invalidate/courses", headers=as_user(ADMIN)).status_code == 200
        assert client.get("/api/cache/stats", headers=as_user(STAFF)).status_code == 200

    def test_conflict_and_invalid_saves(self, client):
        opened = client.get("/api/permissions", headers=as_user(ADMIN)).json()
        enforce(client)
        stale = client.put("/api/permissions", json=opened, headers=as_user(ADMIN))
        assert stale.status_code == 409
        current = client.get("/api/permissions", headers=as_user(ADMIN)).json()
        bad = client.put("/api/permissions", headers=as_user(ADMIN), json={
            **current, "roles": {"r": {"name": "R", "tools": ["nope"]}}})
        assert bad.status_code == 422
        assert "unknown tools" in bad.json()["detail"]

    def test_changes_are_in_the_activity_log(self, client):
        enforce(client, roles=REPORTS)
        rows = client.get("/api/activity", params={"tool": "permissions"},
                          headers=as_user(ADMIN)).json()["rows"]
        assert rows[0]["user"] == ADMIN
        assert rows[0]["method"] == "PUT"
        assert '"reports"' in rows[0]["detail"]
