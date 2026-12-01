"""
Server-side bookkeeping for each run's temp working folder.

A finished run's archive lives in a temp folder on the server. That
folder's path must never reach the browser (the job result is sent to
clients both by ``GET /{job_id}`` and by the SSE ``result`` event), so
the orchestrator records it here, keyed by job id, and the download and
cancel routes look it up here instead of reading it from the result.
"""

from __future__ import annotations

import shutil
from pathlib import Path

_WORKSPACES: dict[str, Path] = {}


def register(job_id: str, job_dir: Path) -> None:
    """Remember that ``job_id``'s archive lives in ``job_dir``. Called by the orchestrator once the archive is written."""
    _WORKSPACES[job_id] = job_dir


def get(job_id: str) -> Path | None:
    """Return the temp folder holding ``job_id``'s archive, or None if there isn't one (or it was already cleaned up)."""
    return _WORKSPACES.get(job_id)


def cleanup(job_id: str) -> None:
    """Delete ``job_id``'s temp folder and forget it. Safe to call more than once or for a job that never had one."""
    job_dir = _WORKSPACES.pop(job_id, None)
    if job_dir is not None:
        shutil.rmtree(job_dir, ignore_errors=True)
