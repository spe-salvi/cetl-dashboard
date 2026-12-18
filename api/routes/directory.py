"""
The dashboard's AD group (``api.directory``).

- ``GET /api/directory`` — the group set in ``DASHBOARD_AD_GROUP`` (null if
  unset) and the members from the last lookup, with display names, for the
  Permissions and Activity pages. Admins only once permissions are enforced.
- ``POST /api/directory/sync`` — read the group's members from AD now and
  keep them. Admins only. It reads AD and changes no permissions: the
  Permissions page adds the new people to its unsaved changes, and nothing
  applies until an admin saves.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from api import directory
from api.permissions import require_admin, require_admin_if_enforced

router = APIRouter(prefix="/api/directory", tags=["directory"])


def _view(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    group = directory.group_from_env()
    # A lookup of a different group (the setting changed) no longer applies.
    if snapshot and snapshot.get("group") != group:
        snapshot = None
    return {
        "group": group,
        "synced_at": snapshot.get("synced_at") if snapshot else None,
        "members": snapshot.get("members", []) if snapshot else [],
    }


@router.get("", dependencies=[Depends(require_admin_if_enforced)])
async def get_directory() -> dict[str, Any]:
    """The configured group and its members as of the last lookup."""
    return _view(directory.load_snapshot())


@router.post("/sync", dependencies=[Depends(require_admin)])
async def sync_directory() -> dict[str, Any]:
    """Read the group's members from AD now."""
    group = directory.group_from_env()
    if not group:
        raise HTTPException(
            409, f"No AD group is set. Add {directory.GROUP_ENV} to the server's .env and restart the service.")
    try:
        members = await asyncio.to_thread(directory.fetch_group_members, group)
    except directory.DirectoryError as exc:
        raise HTTPException(502, str(exc)) from None
    return _view(directory.save_snapshot(group, members))
