"""
Who is in the dashboard's AD group, so admins don't type people in by hand.

IIS lets in only the members of one AD group (``setup-iis.ps1
-AllowedGroup``). Set the same group in ``DASHBOARD_AD_GROUP`` (e.g.
``EXAMPLE\\Dashboard Users``) and an admin can load its members
onto the Permissions page; the Activity page then offers everyone in the
group in its person filter, with their display names.

The lookup runs PowerShell's ``[adsisearcher]`` (ADSI, built into Windows,
no RSAT module needed) as the account the dashboard service runs under: on
a domain-joined server, its virtual account (``NT SERVICE\cetl-dashboard``)
reaches AD as the computer account, which may read group membership by
default. No password is stored.
Members of nested groups are included (the LDAP "in chain" rule); disabled
accounts are left out. It only reads AD; nothing is ever written to it.

The last result is kept in ``directory.json`` next to the permissions file
(``directory_path``), so the pages don't query AD on every load; an admin
loads it again with the button on the Permissions page.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from elearning_shared import paths

logger = logging.getLogger(__name__)

GROUP_ENV = "DASHBOARD_AD_GROUP"
TIMEOUT_SECONDS = 60

# Reads the group named in $env:CETL_AD_GROUP and prints its members as JSON
# ([{sam, display}]). The name travels in an environment variable, not in the
# script text, and is escaped for the LDAP filter, so no value is ever run.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Format-LdapValue([string]$v) {
  $v -replace '\\', '\5c' -replace '\*', '\2a' -replace '\(', '\28' -replace '\)', '\29' -replace "`0", '\00'
}
$name = $env:CETL_AD_GROUP
$group = ([adsisearcher]"(&(objectCategory=group)(|(sAMAccountName=$(Format-LdapValue $name))(cn=$(Format-LdapValue $name))))").FindOne()
if (-not $group) { [Console]::Error.WriteLine("AD group not found: $name"); exit 3 }
$dn = [string]$group.Properties['distinguishedname'][0]
$s = [adsisearcher]"(&(objectCategory=person)(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2))(memberOf:1.2.840.113556.1.4.1941:=$(Format-LdapValue $dn)))"
$s.PageSize = 1000
[void]$s.PropertiesToLoad.Add('samaccountname')
[void]$s.PropertiesToLoad.Add('displayname')
$out = foreach ($r in $s.FindAll()) {
  [pscustomobject]@{ sam = [string]$r.Properties['samaccountname'][0]; display = [string]$r.Properties['displayname'][0] }
}
ConvertTo-Json -InputObject @($out) -Compress
"""


class DirectoryError(Exception):
    """The group couldn't be read; the message says why, in words for an admin."""


def group_from_env() -> str | None:
    """``DASHBOARD_AD_GROUP``, trimmed, or None when unset."""
    return os.environ.get(GROUP_ENV, "").strip() or None


def split_group(group: str) -> tuple[str, str]:
    """``"EXAMPLE\\CETL Users"`` -> ``("EXAMPLE", "CETL Users")``; no domain -> this server's (USERDOMAIN)."""
    domain, sep, name = group.rpartition("\\")
    if not sep:
        domain = os.environ.get("USERDOMAIN", "")
    return domain.strip(), name.strip()


def directory_path() -> Path:
    """Where the last lookup is kept: ``directory.json`` beside the permissions file."""
    return paths.permissions_path().with_name("directory.json")


def _run_powershell(group_name: str) -> str:
    """Run the lookup script; its stdout (JSON). Raises DirectoryError on any failure."""
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe:
        raise DirectoryError("Reading AD needs Windows PowerShell, so it only works on the dashboard server.")
    encoded = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        done = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            env={**os.environ, "CETL_AD_GROUP": group_name},
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise DirectoryError(f"AD didn't answer within {TIMEOUT_SECONDS} seconds.") from None
    stdout = done.stdout.decode("utf-8", "replace")
    stderr = done.stderr.decode("utf-8", "replace").strip()
    if done.returncode != 0:
        if done.returncode == 3:
            raise DirectoryError(f"AD group not found: {group_name}. Check {GROUP_ENV} in .env.")
        logger.warning("AD lookup failed (exit %s): %s", done.returncode, stderr)
        first = stderr.splitlines()[0] if stderr else f"exit code {done.returncode}"
        raise DirectoryError(f"Couldn't read the AD group: {first}")
    return stdout


def fetch_group_members(
    group: str, *, run: Callable[[str], str] = _run_powershell,
) -> list[dict[str, str]]:
    """
    Everyone in ``group`` (nested groups included, disabled accounts left
    out) as ``{"name": "DOMAIN\\sam", "display_name": ...}``, sorted by
    display name. ``run`` is swapped out in tests.
    """
    domain, name = split_group(group)
    if not name:
        raise DirectoryError(f"{GROUP_ENV} has no group name in it.")
    raw = run(name).strip() or "[]"
    try:
        rows = json.loads(raw)
    except ValueError:
        logger.warning("AD lookup printed something that isn't JSON: %.200s", raw)
        raise DirectoryError("AD lookup returned something unexpected; see the dashboard log.") from None
    if isinstance(rows, dict):  # one member: PowerShell may print a bare object
        rows = [rows]
    members: dict[str, dict[str, str]] = {}
    for row in rows if isinstance(rows, list) else []:
        sam = str((row or {}).get("sam") or "").strip()
        if not sam:
            continue
        full = f"{domain}\\{sam}" if domain else sam
        members[full.lower()] = {"name": full, "display_name": str(row.get("display") or "").strip() or sam}
    return sorted(members.values(), key=lambda m: (m["display_name"].lower(), m["name"].lower()))


def load_snapshot(path: Path | None = None) -> dict[str, Any] | None:
    """The last lookup (``{group, synced_at, members}``), or None if there isn't a readable one."""
    path = path or directory_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("Ignoring unreadable AD snapshot %s", path)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("members"), list):
        return None
    return data


def save_snapshot(group: str, members: list[dict[str, str]], path: Path | None = None) -> dict[str, Any]:
    """Keep a lookup's result; returns what was saved."""
    path = path or directory_path()
    data = {
        "group": group,
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "members": members,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return data
