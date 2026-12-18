"""
Run history for readygo_feed: the last finished run of each term, kept on
disk so the next run of the same term can list what changed.

Only runs of the *same* term are ever compared (Fall 2026 with Fall 2026,
never with Summer 2026 or Fall 2025). A run is keyed by account, term and
course search term, since a different search term matches a different set
of courses and comparing the two would only show noise.

LAYOUT
------
    {READYGO_DATA_PATH or <CETL_DATA_DIR>/data/readygo_feed}/
        runs/
            <account>-<term>-<search-term-slug>.json   latest run of that term

Each file holds one snapshot (see ``build_snapshot``). Only the latest run
is kept: every finished run replaces the file, so the next run compares
with the one just before it.

Single dashboard process, a few runs a term: write-then-rename is enough,
no locking.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path

from elearning_shared import paths

from tools.readygo_feed.service import Segment

logger = logging.getLogger(__name__)

RUNS_SUBDIR = "runs"


def runs_dir() -> Path:
    """Folder of saved runs, read from the environment on every call so tests can redirect it."""
    return paths.tool_data_dir("readygo_feed", "READYGO_DATA_PATH") / RUNS_SUBDIR


def _slug(text: str) -> str:
    """Lower-case `text` and reduce it to letters, digits and single hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "none"


def run_path(account_id: int | str, term_id: int | str, search_term: str) -> Path:
    """Where the latest run for this account, term and search term is kept."""
    return runs_dir() / f"{_slug(str(account_id))}-{_slug(str(term_id))}-{_slug(search_term)}.json"


def build_snapshot(
    *,
    job_id: str,
    run_at: str,
    account_id: int | str,
    term_id: int | str,
    term_name: str | None,
    search_term: str,
    semester_type: str,
    segments: list[Segment],
) -> dict:
    """The record saved for one finished run: who ran what, and each segment's courses."""
    return {
        "job_id": job_id,
        "run_at": run_at,
        "account_id": account_id,
        "term_id": term_id,
        "term_name": term_name,
        "search_term": search_term,
        "semester_type": semester_type,
        "segments": {
            seg.label: [
                {
                    "course_id": c.course_id,
                    "course_code": c.course_code,
                    "sis_course_id": c.sis_course_id or "",
                }
                for c in seg.courses
            ]
            for seg in segments
        },
    }


def load_previous(account_id: int | str, term_id: int | str, search_term: str) -> dict | None:
    """
    The last saved run of this term, or None if there isn't one.

    A file that can't be read or parsed is logged and treated as missing,
    so a damaged history never stops a run; the run then replaces it.
    """
    path = run_path(account_id, term_id, search_term)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("readygo_feed: ignoring unreadable run history %s: %s", path, exc)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("segments"), dict):
        logger.warning("readygo_feed: ignoring malformed run history %s", path)
        return None
    return data


def save_run(snapshot: dict) -> Path:
    """Save `snapshot` as the latest run of its term, replacing the previous one."""
    path = run_path(snapshot["account_id"], snapshot["term_id"], snapshot["search_term"])
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=1)
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path
