"""
Dashboard-wide enrollment term list.

- ``GET /api/terms?account_id=`` — every enrollment term for the account,
  newest first, for the shared term picker on the tool forms.

Every tool that takes a term as a parameter still takes the numeric Canvas
term ID; this endpoint only lets the frontend show "Spring 2027" instead of
asking staff to know that it is term 122.

Beta Canvas is a periodic copy of live, so term IDs match between the two;
the list always comes from live Canvas, whichever instance a tool runs on.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.dependencies import get_canvas
from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings

router = APIRouter(prefix="/api/terms", tags=["terms"])


class TermOut(BaseModel):
    """One enrollment term, as listed in the term picker."""

    id: int
    name: str
    start_at: str | None = None
    end_at: str | None = None


def sort_newest_first(terms: list[dict]) -> list[dict]:
    """
    Order terms by start date, newest first.

    Terms without a start date (Canvas's "Default Term", for one) go last,
    in id order, so the terms people actually pick are at the top.
    """
    dated = [t for t in terms if t.get("start_at")]
    undated = [t for t in terms if not t.get("start_at")]
    dated.sort(key=lambda t: (t["start_at"], t["id"]), reverse=True)
    undated.sort(key=lambda t: t["id"])
    return dated + undated


@router.get("", response_model=list[TermOut])
async def list_terms(
    account_id: int | None = None,
    canvas: CanvasClient = Depends(get_canvas),
) -> list[dict]:
    """List the account's enrollment terms (``CANVAS_ACCOUNT_ID`` if no account is given), newest first."""
    resolved_account_id = account_id or settings.canvas_account_id
    terms = await canvas.get_paginated_json(f"/api/v1/accounts/{resolved_account_id}/terms")
    return [
        {
            "id": t["id"],
            "name": t.get("name") or str(t["id"]),
            "start_at": t.get("start_at"),
            "end_at": t.get("end_at"),
        }
        for t in sort_newest_first(terms)
    ]
