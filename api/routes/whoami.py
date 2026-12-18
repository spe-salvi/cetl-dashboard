"""
Who the backend thinks is signed in.

- ``GET /api/whoami`` — the username IIS passed in the ``X-Remote-User``
  header, or null when there is none.

This is the first step toward activity tracking and per-tool
permissions: both depend on the backend knowing who sent a request. IIS
does the sign-in (Windows Authentication) and the URL Rewrite rule in
``frontend/public/web.config`` copies the signed-in name into the header.
Opening this route on the server shows whether that works: a name means
yes; null means IIS isn't forwarding it (see DEPLOYMENT.md, "Signing in").

Locally, with no IIS in front, ``user`` is always null.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.dependencies import get_current_user

router = APIRouter(prefix="/api/whoami", tags=["whoami"])


class WhoAmIOut(BaseModel):
    """The signed-in user as the backend sees it."""

    user: str | None


@router.get("", response_model=WhoAmIOut)
async def whoami(user: str | None = Depends(get_current_user)) -> WhoAmIOut:
    """Return the username from IIS, or null if none arrived."""
    return WhoAmIOut(user=user)
