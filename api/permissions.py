"""
Per-tool permissions: which signed-in people may use which tools.

Model
-----
- **Roles** are named sets of tools (the office's roles: Assistant Dean,
  Instructional Designer, ...; ``DEFAULT_ROLES`` creates them on first use).
  Each tool belongs to one role at most, and the home page, sidebar and
  Tool Guide list each tool under its role (``display_roles``).
  A role marked ``admin`` grants every tool plus the admin pages
  (Permissions, Activity).
- **People** (``DOMAIN\\user`` as IIS reports it, matched ignoring case) get
  one or more roles. Someone not listed gets **no tools**.
- **Bootstrap admins** come from ``DASHBOARD_ADMINS`` in ``.env`` (names
  separated by commas or semicolons). They are always admins, whatever is
  saved, so nobody can lock every admin out from the page.
- **Enforcement** is off until an admin turns it on from the Permissions
  page. While off, everyone can use every tool and see Activity, as before
  permissions existed; roles can be set up first without locking anyone out.

Storage
-------
One JSON file (``paths.permissions_path()``), read at startup and rewritten
whole (atomically) on each save. Each save bumps ``revision``; a save based
on an older revision is refused, so two admins can't silently overwrite each
other. Saves are API PUTs, so the activity log records who changed what.

Checks
------
``require_tool(slug)`` is attached to each tool's router in ``api.main``;
``require_admin`` guards the Permissions API, and
``require_admin_if_enforced`` the Activity API. Without a store on
``app.state`` (tests that skip the lifespan) every check passes.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, HTTPException, Request

from api.dependencies import get_current_user

logger = logging.getLogger(__name__)

ADMINS_ENV = "DASHBOARD_ADMINS"

# The office's roles, created the first time permissions are opened (no file
# yet), with nobody in them and enforcement off; each tool in one role (as
# agreed with the office, 2026-12-07/10). After the first save the
# Permissions page owns them; changing this list then has no effect.
DEFAULT_ROLES: dict[str, dict[str, Any]] = {
    "assistant-dean": {
        "name": "Assistant Dean",
        "tools": ["teacher_activity_report"],
    },
    "dean": {
        "name": "Dean",
        "tools": ["portfolio_copy"],
    },
    "instructional-designer": {
        "name": "Instructional Designer",
        "tools": [
            "accommodations_audit", "canvas_string_search", "pdf_to_docx",
            "publish_courses", "readygo_feed", "respondus_settings",
            "tii_clarity_courses",
        ],
    },
    "instructional-technologist": {
        "name": "Instructional Technologist",
        "admin": True,
        "tools": [
            "canvas_tab_auditor", "catechism_assessment", "delete_inactive", "download_course_content",
            "gk_student_activity", "gradebook_export", "lpi_management",
            "ms_lti_report", "portfolio_provisioning", "users_without_sis_id",
        ],
    },
    "online-academic-advisor": {
        "name": "Online Academic Advisor",
        "tools": ["ol_student_activity"],
    },
    "swop": {
        "name": "SWOP",
        "tools": [],
    },
}

_ROLE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")


def user_key(user: str) -> str:
    """How a person is stored and matched: trimmed, lower case."""
    return user.strip().lower()


def bootstrap_admins_from_env() -> list[str]:
    """``DASHBOARD_ADMINS`` split on commas / semicolons, blanks dropped."""
    raw = os.environ.get(ADMINS_ENV, "")
    return [name.strip() for name in re.split(r"[;,]", raw) if name.strip()]


def empty_document(roles: dict[str, Any] | None = None) -> dict[str, Any]:
    """Permissions before anything is saved: not enforced, nobody listed, ``roles`` (default none)."""
    return {"revision": 0, "enforced": False, "roles": copy.deepcopy(roles or {}), "users": {}}


class InvalidPermissions(ValueError):
    """A save that would leave the permissions invalid; the message is shown to the admin."""


class PermissionsConflict(InvalidPermissions):
    """A save based on an older revision: someone else saved first."""


class PermissionStore:
    """The permissions document in memory, backed by a JSON file."""

    def __init__(
        self,
        path: str | Path,
        *,
        tools: list[str],
        bootstrap_admins: list[str],
        default_roles: dict[str, Any] | None = None,
    ) -> None:
        """
        Load the file if it exists; ``tools`` are the slugs roles may grant.
        With no file yet, start from ``default_roles`` (not saved until the
        first save).
        """
        self._path = Path(path)
        self._default_roles = default_roles or {}
        self.tools = sorted(tools)
        self.bootstrap_admins = list(bootstrap_admins)
        self._bootstrap_keys = {user_key(u) for u in bootstrap_admins}
        self._lock = threading.Lock()
        self._doc = self._load()

    # ------------------------------------------------------------------
    # File
    # ------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        """Read the file; a missing file is an empty document, an unreadable one is logged and treated as empty."""
        if not self._path.exists():
            return self._normalise(empty_document(self._default_roles), check_tools=False)
        try:
            doc = json.loads(self._path.read_text(encoding="utf-8"))
            return self._normalise(doc, check_tools=False)
        except (OSError, ValueError) as exc:
            logger.error(
                "Could not read permissions file %s (%s); starting with permissions off. "
                "Fix or remove the file and restart.", self._path, exc,
            )
            return empty_document()

    def _write(self, doc: dict[str, Any]) -> None:
        """Write the whole document atomically (temp file, then replace)."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self._path)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def _normalise(self, doc: dict[str, Any], *, check_tools: bool = True) -> dict[str, Any]:
        """
        Return a clean copy of ``doc`` or raise ``InvalidPermissions``.

        Roles need an id (lower-case letters, digits, ``-`` or ``_``), a
        name, and known tools; people need a name and existing roles.
        ``check_tools`` is off when loading, so a tool removed from the
        dashboard doesn't make the saved file unreadable (it's dropped).
        """
        if not isinstance(doc, dict):
            raise InvalidPermissions("Permissions must be an object.")
        roles_in = doc.get("roles") or {}
        users_in = doc.get("users") or {}
        if not isinstance(roles_in, dict) or not isinstance(users_in, dict):
            raise InvalidPermissions("roles and users must be objects.")

        known = set(self.tools)
        roles: dict[str, dict[str, Any]] = {}
        for role_id, role in roles_in.items():
            if not _ROLE_ID.match(str(role_id)):
                raise InvalidPermissions(
                    f"Role id {role_id!r} must be lower-case letters, digits, '-' or '_'.")
            if not isinstance(role, dict):
                raise InvalidPermissions(f"Role {role_id!r} must be an object.")
            name = str(role.get("name") or "").strip()
            if not name:
                raise InvalidPermissions(f"Role {role_id!r} needs a name.")
            tools = [str(t) for t in role.get("tools") or []]
            unknown = sorted(set(tools) - known)
            if unknown and check_tools:
                raise InvalidPermissions(f"Role {name!r} lists unknown tools: {', '.join(unknown)}.")
            roles[role_id] = {
                "name": name,
                "tools": sorted(set(tools) & known),
                "admin": bool(role.get("admin")),
            }

        # Each tool belongs to one role at most: it is listed under that role
        # on the home page. Checked on save only, so a file saved before this
        # rule still loads (display_roles() settles any overlap).
        if check_tools:
            owner: dict[str, str] = {}
            for role in roles.values():
                for tool in role["tools"]:
                    if tool in owner:
                        raise InvalidPermissions(
                            f"{tool} is in both {owner[tool]!r} and {role['name']!r}. "
                            "A tool can belong to one role.")
                    owner[tool] = role["name"]

        users: dict[str, dict[str, Any]] = {}
        for raw_key, person in users_in.items():
            if not isinstance(person, dict):
                raise InvalidPermissions(f"Person {raw_key!r} must be an object.")
            name = str(person.get("name") or raw_key).strip()
            if not name:
                raise InvalidPermissions("A person needs a name.")
            key = user_key(name)
            if key in users:
                raise InvalidPermissions(f"{name} is listed twice.")
            role_ids = [str(r) for r in person.get("roles") or []]
            missing = sorted(set(role_ids) - set(roles))
            if missing:
                raise InvalidPermissions(f"{name} has roles that don't exist: {', '.join(missing)}.")
            users[key] = {"name": name, "roles": sorted(set(role_ids))}

        return {
            "revision": int(doc.get("revision") or 0),
            "enforced": bool(doc.get("enforced")),
            "roles": roles,
            "users": users,
        }

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    @property
    def enforced(self) -> bool:
        """Whether permissions are being applied (off: everyone can use everything)."""
        return self._doc["enforced"]

    def document(self) -> dict[str, Any]:
        """A copy of the saved permissions."""
        return copy.deepcopy(self._doc)

    def _roles_of(self, user: str | None, doc: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        doc = doc or self._doc
        if not user:
            return []
        person = doc["users"].get(user_key(user))
        if not person:
            return []
        return [doc["roles"][r] for r in person["roles"] if r in doc["roles"]]

    def is_admin(self, user: str | None, doc: dict[str, Any] | None = None) -> bool:
        """Bootstrap admin, or holds a role marked admin."""
        if not user:
            return False
        if user_key(user) in self._bootstrap_keys:
            return True
        return any(role["admin"] for role in self._roles_of(user, doc))

    def display_roles(self) -> list[dict[str, Any]]:
        """
        Every role, by name, with the tools listed under it on the home page.

        Normally each tool is in one role. If a saved file has a tool in
        several (saved before that rule), it is shown under a non-admin role
        first (admins can use everything anyway), else the first by name;
        access is unaffected.
        """
        ordered = sorted(self._doc["roles"].items(), key=lambda kv: kv[1]["name"].lower())
        owner: dict[str, str] = {}
        for role_id, role in sorted(ordered, key=lambda kv: kv[1]["admin"]):
            for tool in role["tools"]:
                owner.setdefault(tool, role_id)
        return [
            {
                "id": role_id,
                "name": role["name"],
                "admin": role["admin"],
                "tools": sorted(t for t in role["tools"] if owner.get(t) == role_id),
            }
            for role_id, role in ordered
        ]

    def allowed_tools(self, user: str | None) -> list[str]:
        """Tool slugs this person may use when permissions are enforced."""
        if self.is_admin(user):
            return list(self.tools)
        granted: set[str] = set()
        for role in self._roles_of(user):
            granted.update(role["tools"])
        return sorted(granted)

    def can_use(self, user: str | None, tool: str) -> bool:
        """Whether this person may use this tool right now."""
        if not self.enforced:
            return True
        return tool in self.allowed_tools(user)

    def has_admins(self) -> bool:
        """Whether anyone at all can open the Permissions page."""
        return bool(self._bootstrap_keys) or any(
            any(self._doc["roles"].get(r, {}).get("admin") for r in person["roles"])
            for person in self._doc["users"].values()
        )

    # ------------------------------------------------------------------
    # Saving
    # ------------------------------------------------------------------

    def save(self, doc: dict[str, Any], *, by: str | None) -> dict[str, Any]:
        """
        Replace the permissions with ``doc`` and return the saved copy.

        Refused with ``PermissionsConflict`` if ``doc['revision']`` isn't
        the current revision (someone else saved first), or with
        ``InvalidPermissions`` if it's invalid or if
        it would take admin rights away from ``by``, the person saving.
        """
        with self._lock:
            if int(doc.get("revision", -1)) != self._doc["revision"]:
                raise PermissionsConflict(
                    "Someone else changed the permissions since you opened them. "
                    "Reload the page and make your change again.")
            clean = self._normalise(doc)
            if not self.is_admin(by, clean):
                raise InvalidPermissions(
                    "This would remove your own admin access. Keep an admin role on yourself.")
            clean["revision"] = self._doc["revision"] + 1
            self._write(clean)
            self._doc = clean
            logger.info("Permissions saved by %s (revision %d, enforced=%s)",
                        by, clean["revision"], clean["enforced"])
            return self.document()


# ----------------------------------------------------------------------
# FastAPI checks
# ----------------------------------------------------------------------


def get_permission_store(request: Request) -> PermissionStore | None:
    """The process-wide store, or None when the lifespan hasn't run (tests)."""
    return getattr(request.app.state, "permissions", None)


def require_tool(tool: str) -> Callable[..., None]:
    """A dependency that refuses (403) anyone who may not use ``tool``."""

    def check(
        store: PermissionStore | None = Depends(get_permission_store),
        user: str | None = Depends(get_current_user),
    ) -> None:
        if store is not None and not store.can_use(user, tool):
            raise HTTPException(
                403, "You don't have access to this tool. Ask a dashboard admin to give you a role that includes it.")

    return check


def require_admin(
    store: PermissionStore | None = Depends(get_permission_store),
    user: str | None = Depends(get_current_user),
) -> None:
    """Refuse (403) anyone but an admin, whether or not permissions are enforced."""
    if store is None or store.is_admin(user):
        return
    if not store.has_admins():
        raise HTTPException(
            403, f"No dashboard admins are set up yet. Add {ADMINS_ENV} to the server's .env and restart the service.")
    raise HTTPException(403, "Only dashboard admins can do this.")


def require_admin_if_enforced(
    store: PermissionStore | None = Depends(get_permission_store),
    user: str | None = Depends(get_current_user),
) -> None:
    """Admins only once permissions are enforced; everyone before that."""
    if store is not None and store.enforced and not store.is_admin(user):
        raise HTTPException(403, "Only dashboard admins can do this.")
