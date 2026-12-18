"""
Read the activity log (``api.activity``) for the Activity page.

- ``GET /api/activity`` — entries, newest first, filtered and paged:
  ``user``, ``tool``, ``outcome`` (ok / failed / cancelled), ``since`` and
  ``until`` (ISO times; since inclusive, until exclusive), ``q`` (text
  search), ``limit`` (1–500) and ``offset``. Returns ``{rows, total}``.
- ``GET /api/activity/filters`` — the users and tools in the log, for the
  page's dropdowns.
- ``GET /api/activity/export`` — the same filters as a CSV download (up to
  ``EXPORT_LIMIT`` rows).

These are GETs, so reading the log doesn't add to it. Anyone who can open
the dashboard can read it for now; it moves behind admin permission once
per-tool permissions exist.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from api.activity import (
    OUTCOME_CANCELLED,
    OUTCOME_FAILED,
    OUTCOME_OK,
    ActivityLog,
    parse_time,
)
from api.dependencies import get_activity_log

router = APIRouter(prefix="/api/activity", tags=["activity"])

EXPORT_LIMIT = 50_000

_OUTCOMES = {OUTCOME_OK, OUTCOME_FAILED, OUTCOME_CANCELLED}
_CSV_COLUMNS = (
    "at", "user", "tool", "action", "outcome", "status", "duration_ms",
    "job_id", "kind", "method", "path", "detail",
)


def _filters(
    user: str | None = None,
    tool: str | None = None,
    outcome: str | None = None,
    since: str | None = None,
    until: str | None = None,
    q: str | None = None,
) -> dict:
    """Validate the shared query filters into ``ActivityLog.query`` keyword arguments."""
    if outcome and outcome not in _OUTCOMES:
        raise HTTPException(422, f"outcome must be one of {sorted(_OUTCOMES)}")
    try:
        since_ts = parse_time(since) if since else None
        until_ts = parse_time(until) if until else None
    except ValueError:
        raise HTTPException(422, "since and until must be ISO 8601 times") from None
    return {
        "user": user or None,
        "tool": tool or None,
        "outcome": outcome or None,
        "since": since_ts,
        "until": until_ts,
        "search": (q or "").strip() or None,
    }


@router.get("")
async def list_activity(
    filters: dict = Depends(_filters),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    log: ActivityLog = Depends(get_activity_log),
) -> dict:
    """One page of matching entries, newest first, and how many match in all."""
    rows, total = await log.query(**filters, limit=limit, offset=offset)
    return {"rows": rows, "total": total}


@router.get("/filters")
async def activity_filters(log: ActivityLog = Depends(get_activity_log)) -> dict:
    """The users and tools that appear in the log."""
    return await log.filters()


@router.get("/export")
async def export_activity(
    filters: dict = Depends(_filters),
    log: ActivityLog = Depends(get_activity_log),
) -> StreamingResponse:
    """Matching entries as a CSV file, newest first."""
    rows, _ = await log.query(**filters, limit=EXPORT_LIMIT, offset=0)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="activity_{stamp}.csv"'},
    )
