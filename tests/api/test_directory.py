"""AD group lookup (api.directory) and its routes (/api/directory)."""

from __future__ import annotations

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from api import directory
from api.main import app
from api.dependencies import REMOTE_USER_HEADER as USER_HEADER

ADMIN = "EXAMPLE\\Admin"
GROUP = "EXAMPLE\\Dashboard Users"


def as_user(name):
    return {USER_HEADER: name}


def ps_output(*rows):
    return json.dumps([{"sam": sam, "display": display} for sam, display in rows])


class TestFetchGroupMembers:
    def test_names_get_the_group_domain_and_sort_by_display_name(self):
        seen = []

        def run(name):
            seen.append(name)
            return ps_output(("zjones", "Ann Zed"), ("abe", "Bob Abe"), ("ABE", "Bob Abe"), ("nodisp", ""))

        members = directory.fetch_group_members(GROUP, run=run)
        assert seen == ["Dashboard Users"]
        assert members == [
            {"name": "EXAMPLE\\zjones", "display_name": "Ann Zed"},
            {"name": "EXAMPLE\\ABE", "display_name": "Bob Abe"},  # same person twice -> once
            {"name": "EXAMPLE\\nodisp", "display_name": "nodisp"},
        ]

    def test_a_single_member_printed_as_a_bare_object(self):
        members = directory.fetch_group_members(GROUP, run=lambda _: '{"sam": "solo", "display": "Solo"}')
        assert members == [{"name": "EXAMPLE\\solo", "display_name": "Solo"}]

    def test_empty_group(self):
        assert directory.fetch_group_members(GROUP, run=lambda _: "") == []
        assert directory.fetch_group_members(GROUP, run=lambda _: "[]") == []

    def test_no_domain_uses_this_servers(self, monkeypatch):
        monkeypatch.setenv("USERDOMAIN", "EXAMPLE")
        assert directory.split_group("CETL Users") == ("EXAMPLE", "CETL Users")
        assert directory.split_group(" FUS\\CETL Users ") == ("FUS", "CETL Users")

    def test_garbage_output_is_an_error(self):
        with pytest.raises(directory.DirectoryError, match="unexpected"):
            directory.fetch_group_members(GROUP, run=lambda _: "WARNING: something")

    def test_blank_group_name(self):
        with pytest.raises(directory.DirectoryError, match="no group name"):
            directory.fetch_group_members("EXAMPLE\\", run=lambda _: "[]")


class TestRunPowershell:
    """The real runner, with subprocess faked: the group name goes in the environment, never the script."""

    @pytest.fixture
    def fake_ps(self, monkeypatch):
        calls = []
        result = {"returncode": 0, "stdout": b"[]", "stderr": b""}

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            if result.get("timeout"):
                raise subprocess.TimeoutExpired(args, 60)
            return subprocess.CompletedProcess(args, result["returncode"], result["stdout"], result["stderr"])

        monkeypatch.setattr(directory.shutil, "which", lambda name: "C:\\ps\\powershell.exe")
        monkeypatch.setattr(directory.subprocess, "run", fake_run)
        return calls, result

    def test_passes_the_name_in_the_environment(self, fake_ps):
        calls, _ = fake_ps
        name = "Evil') ; Remove-Item C:\\ -Recurse #"
        assert directory._run_powershell(name) == "[]"
        args, kwargs = calls[0]
        assert kwargs["env"]["CETL_AD_GROUP"] == name
        assert all(name not in a for a in args)
        assert "-EncodedCommand" in args and kwargs["timeout"] == directory.TIMEOUT_SECONDS

    def test_group_not_found(self, fake_ps):
        _, result = fake_ps
        result.update(returncode=3, stderr=b"AD group not found: X")
        with pytest.raises(directory.DirectoryError, match="not found.*DASHBOARD_AD_GROUP"):
            directory._run_powershell("X")

    def test_other_failure_shows_the_first_error_line(self, fake_ps):
        _, result = fake_ps
        result.update(returncode=1, stderr=b"The specified domain either does not exist\r\nat line 7")
        with pytest.raises(directory.DirectoryError, match="domain either does not exist$"):
            directory._run_powershell("X")

    def test_timeout(self, fake_ps):
        _, result = fake_ps
        result["timeout"] = True
        with pytest.raises(directory.DirectoryError, match="didn't answer"):
            directory._run_powershell("X")

    def test_no_powershell(self, monkeypatch):
        monkeypatch.setattr(directory.shutil, "which", lambda name: None)
        with pytest.raises(directory.DirectoryError, match="only works on the dashboard server"):
            directory._run_powershell("X")


class TestSnapshot:
    def test_saved_beside_the_permissions_file(self, tmp_path):
        assert directory.directory_path() == tmp_path / "directory.json"  # PERMISSIONS_PATH is in tmp_path
        assert directory.load_snapshot() is None
        saved = directory.save_snapshot(GROUP, [{"name": "EXAMPLE\\a", "display_name": "A"}])
        assert directory.load_snapshot() == saved
        assert saved["synced_at"]

    def test_unreadable_file_is_ignored(self, tmp_path):
        directory.directory_path().write_text("{nope", encoding="utf-8")
        assert directory.load_snapshot() is None


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("DASHBOARD_ADMINS", ADMIN)
    monkeypatch.setenv("DASHBOARD_AD_GROUP", GROUP)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fake_ad(monkeypatch):
    members = [{"name": "EXAMPLE\\jdoe", "display_name": "Jane Doe"}]
    monkeypatch.setattr(directory, "fetch_group_members", lambda group: list(members))
    return members


class TestRoutes:
    def test_nothing_loaded_yet(self, client):
        res = client.get("/api/directory", headers=as_user(ADMIN))
        assert res.status_code == 200
        assert res.json() == {"group": GROUP, "synced_at": None, "members": []}

    def test_sync_reads_ad_and_keeps_the_result(self, client, fake_ad):
        res = client.post("/api/directory/sync", headers=as_user(ADMIN))
        assert res.status_code == 200
        assert res.json()["members"] == fake_ad
        assert client.get("/api/directory", headers=as_user(ADMIN)).json()["members"] == fake_ad

    def test_sync_is_admins_only(self, client, fake_ad):
        assert client.post("/api/directory/sync", headers=as_user("EXAMPLE\\jdoe")).status_code == 403

    def test_reading_is_open_until_enforced(self, client, fake_ad):
        client.post("/api/directory/sync", headers=as_user(ADMIN))
        assert client.get("/api/directory", headers=as_user("EXAMPLE\\jdoe")).status_code == 200
        perms = client.get("/api/permissions", headers=as_user(ADMIN)).json()
        client.put("/api/permissions", headers=as_user(ADMIN), json={
            "revision": perms["revision"], "enforced": True, "roles": perms["roles"], "users": perms["users"]})
        assert client.get("/api/directory", headers=as_user("EXAMPLE\\jdoe")).status_code == 403

    def test_ad_errors_are_reported(self, client, monkeypatch):
        def fail(group):
            raise directory.DirectoryError("AD group not found: X")
        monkeypatch.setattr(directory, "fetch_group_members", fail)
        res = client.post("/api/directory/sync", headers=as_user(ADMIN))
        assert res.status_code == 502
        assert res.json()["detail"] == "AD group not found: X"

    def test_no_group_set(self, monkeypatch):
        monkeypatch.setenv("DASHBOARD_ADMINS", ADMIN)
        with TestClient(app) as c:
            assert c.get("/api/directory", headers=as_user(ADMIN)).json()["group"] is None
            res = c.post("/api/directory/sync", headers=as_user(ADMIN))
        assert res.status_code == 409
        assert "DASHBOARD_AD_GROUP" in res.json()["detail"]

    def test_a_lookup_of_another_group_is_not_shown(self, client, monkeypatch):
        directory.save_snapshot("EXAMPLE\\Old Group", [{"name": "EXAMPLE\\x", "display_name": "X"}])
        assert client.get("/api/directory", headers=as_user(ADMIN)).json()["members"] == []

    def test_sync_is_in_the_activity_log(self, client, fake_ad):
        client.post("/api/directory/sync", headers=as_user(ADMIN))
        rows = client.get("/api/activity", headers=as_user(ADMIN)).json()["rows"]
        assert any(r["path"] == "/api/directory/sync" and r["user"] == ADMIN for r in rows)
