"""
Permissions API (``api.permissions``) and what the signed-in person may do.

- ``GET /api/me`` — for the frontend: who you are, whether you're an admin,
  whether permissions are enforced, the tools you may use (every tool while
  not enforced), and every role with the tools listed under it, which the
  home page, sidebar and Tool Guide group by. Anyone signed in.
- ``GET /api/permissions`` — the saved roles and people, plus every tool
  slug and the bootstrap admins from ``.env``. Admins only.
- ``PUT /api/permissions`` — replace roles, people and the enforcement
  switch in one save; send back the ``revision`` you loaded. 409 if someone
  saved in between, 422 if invalid or if it would remove your own admin
  access. Admins only. Logged in the activity log like any other change.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from api.dependencies import get_current_user
from api.permissions import (
    InvalidPermissions,
    PermissionsConflict,
    PermissionStore,
    get_permission_store,
    require_admin,
)

me_router = APIRouter(prefix="/api/me", tags=["permissions"])
router = APIRouter(prefix="/api/permissions", tags=["permissions"], dependencies=[Depends(require_admin)])


@me_router.get("")
async def me(
    user: str | None = Depends(get_current_user),
    store: PermissionStore | None = Depends(get_permission_store),
) -> dict[str, Any]:
    """What the signed-in person may see; ``tools`` is null when every tool is open to them."""
    if store is None:
        return {"user": user, "admin": False, "enforced": False, "tools": None, "roles": []}
    admin = store.is_admin(user)
    return {
        "user": user,
        "admin": admin,
        "enforced": store.enforced,
        "tools": store.allowed_tools(user) if store.enforced and not admin else None,
        "roles": store.display_roles(),
    }


def _view(store: PermissionStore) -> dict[str, Any]:
    return {**store.document(), "tools": store.tools, "bootstrap_admins": store.bootstrap_admins}


@router.get("")
async def get_permissions(store: PermissionStore = Depends(get_permission_store)) -> dict[str, Any]:
    """The saved permissions, every tool slug, and the bootstrap admins."""
    return _view(store)


@router.put("")
async def save_permissions(
    doc: dict[str, Any] = Body(...),
    store: PermissionStore = Depends(get_permission_store),
    user: str | None = Depends(get_current_user),
) -> dict[str, Any]:
    """Save roles, people and the enforcement switch together."""
    try:
        store.save(doc, by=user)
    except PermissionsConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except InvalidPermissions as exc:
        raise HTTPException(422, str(exc)) from None
    return _view(store)
