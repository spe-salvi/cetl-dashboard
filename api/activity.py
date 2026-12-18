"""
Activity log: who did what in the dashboard, and how it went.

Two kinds of entry go into one SQLite table (``paths.activity_db_path()``):

- **request** — written by ``ActivityMiddleware`` for each ``/api`` call
  that does something: every POST / PUT / PATCH / DELETE (start a run,
  cancel it, upload or delete a file, clear the cache) and every download.
  Other GETs — progress streams, status polls, form data — are the page
  checking on things by itself and are not logged.
- **job** — written by the job registry's ``on_finish`` hook (wired up in
  ``api.main``) when a run ends: succeeded, failed or cancelled, with the
  error if any. It shares ``job_id`` with the request that started it.

Each entry has the signed-in user from IIS (``X-Remote-User``; None
locally), the tool (from the URL), a short action, the outcome (``ok``,
``failed`` or ``cancelled``), how long it took, and the request's JSON
parameters (fields named like a password, secret or token are blanked).

Entries older than ``RETENTION_DAYS`` are deleted when the log opens and
then about once a day. Writing an entry never affects the request or job
it describes: a failure is logged and dropped.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import aiosqlite
from starlette.datastructures import Headers

from api.dependencies import REMOTE_USER_HEADER
from elearning_shared.jobs import Job, JobStatus
from elearning_shared.request_context import RequestInfo, current_request

logger = logging.getLogger(__name__)

RETENTION_DAYS = 365

OUTCOME_OK = "ok"
OUTCOME_FAILED = "failed"
OUTCOME_CANCELLED = "cancelled"

_DETAIL_LIMIT = 4000          # characters of parameters kept per entry
_BODY_LIMIT = 64 * 1024       # bytes of request body read for parameters
_PURGE_EVERY = timedelta(days=1)
_SENSITIVE = re.compile(r"password|secret|token|otp", re.IGNORECASE)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_QUIET_METHODS = {"GET", "HEAD", "OPTIONS"}

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS activity (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        at          TEXT NOT NULL,      -- UTC, ISO 8601 (timestamp())
        user        TEXT,
        kind        TEXT NOT NULL,      -- 'request' | 'job'
        tool        TEXT,
        action      TEXT NOT NULL,
        method      TEXT,
        path        TEXT,
        status      INTEGER,            -- HTTP status (requests only)
        outcome     TEXT NOT NULL,      -- 'ok' | 'failed' | 'cancelled'
        duration_ms INTEGER,
        job_id      TEXT,
        detail      TEXT                -- JSON parameters, or a job's error
    )
    """,
    "CREATE INDEX IF NOT EXISTS activity_at ON activity (at)",
)

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
)

_COLUMNS = (
    "id", "at", "user", "kind", "tool", "action", "method", "path",
    "status", "outcome", "duration_ms", "job_id", "detail",
)


def timestamp(moment: datetime | None = None) -> str:
    """UTC ISO 8601 text, the one format stored in ``at``, so text order is time order."""
    moment = moment or datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_time(text: str) -> str:
    """Normalise a client-supplied ISO time (``Z`` or offset; naive = UTC) to ``timestamp()`` form."""
    moment = datetime.fromisoformat(text.strip())
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return timestamp(moment)


class ActivityLog:
    """Append-only activity log in SQLite; one aiosqlite connection opened on first use."""

    def __init__(self, path: str | Path, *, retention_days: int = RETENTION_DAYS) -> None:
        """Remember the path; nothing touches the disk until the first call."""
        self._path = Path(path)
        self._retention = timedelta(days=retention_days)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()
        self._closed = False
        self._last_purge: datetime | None = None

    async def _connection(self) -> aiosqlite.Connection:
        """Open the database (schema, pragmas, first purge) once."""
        if self._conn is not None:
            return self._conn
        async with self._lock:
            if self._conn is None:
                conn = await aiosqlite.connect(self._path)
                for pragma in _PRAGMAS:
                    await conn.execute(pragma)
                for statement in _SCHEMA:
                    await conn.execute(statement)
                await conn.commit()
                self._conn = conn
                await self.purge()
        return self._conn

    async def record(
        self,
        *,
        kind: str,
        action: str,
        outcome: str,
        user: str | None = None,
        tool: str | None = None,
        method: str | None = None,
        path: str | None = None,
        status: int | None = None,
        duration_ms: int | None = None,
        job_id: str | None = None,
        detail: str | None = None,
        at: datetime | None = None,
    ) -> None:
        """Append one entry. Never raises: a failure is logged and the entry dropped."""
        if self._closed:
            logger.info("Activity log closed; dropped %s %s for %s", kind, action, user)
            return
        try:
            conn = await self._connection()
            await conn.execute(
                "INSERT INTO activity (at, user, kind, tool, action, method, path, status,"
                " outcome, duration_ms, job_id, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (timestamp(at), user, kind, tool, action, method, path, status,
                 outcome, duration_ms, job_id, detail),
            )
            await conn.commit()
            now = datetime.now(timezone.utc)
            if self._last_purge is None or now - self._last_purge >= _PURGE_EVERY:
                await self.purge()
        except Exception:
            logger.exception("Could not write activity entry: %s %s by %s", kind, action, user)

    async def purge(self) -> int:
        """Delete entries older than the retention period; return how many."""
        conn = self._conn
        if conn is None:
            return 0
        now = datetime.now(timezone.utc)
        cursor = await conn.execute(
            "DELETE FROM activity WHERE at < ?", (timestamp(now - self._retention),)
        )
        await conn.commit()
        self._last_purge = now
        if cursor.rowcount:
            logger.info("Activity log: removed %d entries older than %s", cursor.rowcount, self._retention)
        return cursor.rowcount

    async def query(
        self,
        *,
        user: str | None = None,
        tool: str | None = None,
        outcome: str | None = None,
        since: str | None = None,
        until: str | None = None,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """
        Entries matching every filter given, newest first, and the total match count.

        ``user`` ignores case (Windows doesn't care how a name was typed);
        ``since`` is inclusive and ``until`` exclusive (``timestamp()`` form);
        ``search`` is a case-insensitive substring of user, tool, action, path
        or parameters.
        """
        where: list[str] = []
        args: list[Any] = []
        if user:
            where.append("user = ? COLLATE NOCASE")
            args.append(user)
        if tool:
            where.append("tool = ?")
            args.append(tool)
        if outcome:
            where.append("outcome = ?")
            args.append(outcome)
        if since:
            where.append("at >= ?")
            args.append(since)
        if until:
            where.append("at < ?")
            args.append(until)
        if search:
            like = f"%{search}%"
            where.append(
                "(user LIKE ? OR tool LIKE ? OR action LIKE ? OR path LIKE ? OR detail LIKE ?)"
            )
            args.extend([like] * 5)
        clause = f" WHERE {' AND '.join(where)}" if where else ""

        conn = await self._connection()
        async with conn.execute(f"SELECT COUNT(*) FROM activity{clause}", args) as cur:
            (total,) = await cur.fetchone()
        async with conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM activity{clause}"
            # On a tied time, a run's outcome lists after the request that started it.
            " ORDER BY at DESC, (kind = 'job') DESC, id DESC LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ) as cur:
            rows = [dict(zip(_COLUMNS, row)) for row in await cur.fetchall()]
        return rows, total

    async def filters(self) -> dict[str, list[str]]:
        """The users and tools that appear in the log, for the page's dropdowns."""
        conn = await self._connection()
        async with conn.execute(
            "SELECT DISTINCT user FROM activity WHERE user IS NOT NULL ORDER BY user COLLATE NOCASE"
        ) as cur:
            users = [row[0] for row in await cur.fetchall()]
        async with conn.execute(
            "SELECT DISTINCT tool FROM activity WHERE tool IS NOT NULL ORDER BY tool"
        ) as cur:
            tools = [row[0] for row in await cur.fetchall()]
        return {"users": users, "tools": tools}

    async def close(self) -> None:
        """Close the connection; later ``record`` calls are dropped (logged)."""
        self._closed = True
        if self._conn is not None:
            await self._conn.close()
            self._conn = None


_JOB_OUTCOMES = {
    JobStatus.SUCCEEDED: (OUTCOME_OK, "Run finished"),
    JobStatus.FAILED: (OUTCOME_FAILED, "Run failed"),
    JobStatus.CANCELLED: (OUTCOME_CANCELLED, "Run cancelled"),
}


async def record_job(log: ActivityLog, job: Job) -> None:
    """Log how a run ended: the job registry's ``on_finish`` hook (see ``api.main``)."""
    outcome, action = _JOB_OUTCOMES.get(job.status, (OUTCOME_FAILED, f"Run {job.status.value}"))
    duration_ms = None
    if job.started_at and job.finished_at:
        duration_ms = round((job.finished_at - job.started_at).total_seconds() * 1000)
    await log.record(
        kind="job",
        user=job.user,
        tool=job.tool,
        action=action,
        outcome=outcome,
        duration_ms=duration_ms,
        job_id=job.id,
        detail=job.error,
        at=job.finished_at,
    )


# ----------------------------------------------------------------------
# Deciding what a request was
# ----------------------------------------------------------------------


def should_log(method: str, path: str) -> bool:
    """Log every /api call that changes or starts something, and every download."""
    if not path.startswith("/api/"):
        return False
    return method not in _QUIET_METHODS or path.rstrip("/").endswith("/download")


def describe(method: str, path: str, started_jobs: list[str]) -> tuple[str | None, str, str | None]:
    """
    Return ``(tool, action, job_id)`` for a logged request.

    ``tool`` is the first segment after ``/api/``. ``job_id`` is the job the
    request started, or the one named in its URL (cancel, download).
    """
    parts = [p for p in path.split("/") if p][1:]  # drop "api"
    tool = parts[0] if parts else None
    rest = parts[1:]
    url_job = next((p for p in rest if _UUID.match(p)), None)
    job_id = started_jobs[0] if started_jobs else url_job

    if started_jobs:
        action = "Started a run"
    elif method == "DELETE" and len(rest) == 1 and url_job:
        action = "Cancelled a run"
    elif rest and rest[-1] == "download":
        action = "Downloaded results"
    else:
        shown = "/".join("{job}" if _UUID.match(p) else p for p in rest)
        action = f"{method} /{shown}"
    return tool, action, job_id


def _redact(value: Any) -> Any:
    """Blank any field whose name looks like a password, secret or token."""
    if isinstance(value, dict):
        return {
            k: ("***" if _SENSITIVE.search(str(k)) else _redact(v)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def request_detail(content_type: str, body: bytes, query_string: bytes) -> str | None:
    """The request's parameters as JSON text: the JSON body, else the query string."""
    params: Any = None
    if "application/json" in content_type and body:
        try:
            params = json.loads(body)
        except ValueError:
            params = None
    if params is None and query_string:
        params = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(query_string.decode("latin-1")).items()}
    if params is None:
        return None
    text = json.dumps(_redact(params), separators=(",", ":"), default=str)
    return text if len(text) <= _DETAIL_LIMIT else text[: _DETAIL_LIMIT - 1] + "…"


# ----------------------------------------------------------------------
# Middleware
# ----------------------------------------------------------------------


class ActivityMiddleware:
    """
    Pure ASGI middleware (not BaseHTTPMiddleware, which breaks streaming
    responses) for every ``/api`` request:

    1. sets ``current_request`` so jobs record who started them;
    2. for requests ``should_log`` picks, records an activity entry once the
       response has been sent (status, duration, parameters, job id).

    The log is ``app.state.activity``; without it (tests that skip the
    lifespan) nothing is written.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        user = (headers.get(REMOTE_USER_HEADER) or "").strip() or None
        info = RequestInfo(user=user)
        token = current_request.set(info)
        method, path = scope["method"], scope["path"]

        if not should_log(method, path):
            try:
                await self.app(scope, receive, send)
            finally:
                current_request.reset(token)
            return

        content_type = headers.get("content-type", "")
        capture = "application/json" in content_type
        body = bytearray()
        status: int | None = None

        async def receive_and_keep():
            message = await receive()
            if capture and message["type"] == "http.request" and len(body) < _BODY_LIMIT:
                body.extend(message.get("body", b""))
            return message

        async def send_and_note(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        # Entries are stamped with when the request arrived, so a run that
        # finishes quickly still lists after the request that started it.
        arrived = datetime.now(timezone.utc)
        started = time.perf_counter()
        try:
            await self.app(scope, receive_and_keep, send_and_note)
        except Exception:
            status = status or 500
            raise
        finally:
            current_request.reset(token)
            log: ActivityLog | None = getattr(scope["app"].state, "activity", None)
            if log is not None:
                tool, action, job_id = describe(method, path, info.job_ids)
                final = status or 500
                await log.record(
                    kind="request",
                    user=user,
                    tool=tool,
                    action=action,
                    method=method,
                    path=path,
                    status=final,
                    outcome=OUTCOME_OK if final < 400 else OUTCOME_FAILED,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                    job_id=job_id,
                    detail=request_detail(content_type, bytes(body), scope.get("query_string", b"")),
                    at=arrived,
                )
