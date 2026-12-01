"""
storage.py

Persistent, on-disk storage for the three LPI Management input files that
are expensive or awkward to re-upload every run: the Nat Sci Core course
list, the historical evaluation CSVs (one per past term, accumulating over
time), and the raw Section Master export.

WHY THIS EXISTS
----------------
routes.py originally treated every upload as transient: a file lived only
for the duration of one POST /run request, then was discarded. In
practice:
  - Nat Sci Core and the historical eval-term CSVs almost never change
    run to run — re-uploading them every time is pure friction.
  - Section Master DOES change (a new one is produced each refresh, e.g.
    by a local script run against the datalake), but it's still something
    the user wants to "drop in once and leave" rather than attach to
    every single run.

So this module gives each of the three a durable home on disk, with
list/upload(-replace)/delete operations, and routes.py's POST /run falls
back to whatever's stored when a given file isn't attached to that
request. This mirrors download_course_content's/delete_inactive's use of
local disk for job-scoped artifacts, just promoted from "job-scoped" to
"persistent" — there's no job here (see routes.py's DESIGN DECISION 1),
so these live under their own stable directory instead of a job id.

LAYOUT
------
    {DATA_DIR}/
        nat_sci_core.xlsx
        section_master.xlsx
        history/
            evaluation_list_Fa25.csv
            evaluation_list_Sp26.csv
            ...

History files are keyed by their own filename (not re-derived/parsed for
a "term" — the reference's load_evaluation_history() already extracts the
term from the filename itself via a glob, see ingestion/eval_history.py),
so uploading a file with the same name as one already stored replaces it;
a different name adds a new one alongside the rest. This is how
"accumulates over time, one per term" naturally falls out of a plain
filename-keyed directory, with no separate metadata/database needed.

NOT THREAD-SAFE ACROSS PROCESSES
---------------------------------
Single dashboard process, infrequent admin-driven writes (one person
uploading/replacing a handful of files a few times a term) — a
write-then-rename is enough; no file locking. The rename is retried
briefly on Windows "Access is denied" (see _replace_with_retry).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from elearning_shared import paths

DATA_DIR = paths.tool_data_dir("lpi_management", "LPI_MANAGEMENT_DATA_PATH")
HISTORY_SUBDIR = "history"

NAT_SCI_CORE_FILENAME = "nat_sci_core.xlsx"
SECTION_MASTER_FILENAME = "section_master.xlsx"


@dataclass
class StoredFile:
    """One file's identity + metadata, as returned by the list/upload endpoints."""

    name: str  # for nat_sci_core/section_master: fixed; for history: the uploaded filename
    size_bytes: int
    uploaded_at: str  # ISO 8601, UTC


def _history_dir() -> Path:
    """Return the history/ subfolder, creating it on first use."""
    d = DATA_DIR / HISTORY_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stat_to_stored_file(name: str, path: Path) -> StoredFile:
    """Build the name/size/modified-time record the API returns for one file on disk."""
    st = path.stat()
    return StoredFile(
        name=name,
        size_bytes=st.st_size,
        uploaded_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    )


# How many times, and how long between tries, to retry the final rename
# when Windows reports the destination as locked (see _replace_with_retry).
REPLACE_ATTEMPTS = 6
REPLACE_BASE_DELAY_SECONDS = 0.05


def _replace_with_retry(src: str, dst: Path) -> None:
    """
    Rename the temp file over the real one, retrying briefly on PermissionError.

    On Windows, os.replace fails with "Access is denied" while another
    process has the destination open, e.g. antivirus scanning a file we
    just wrote, or the OneDrive sync client uploading it (the default
    data/ folder lives inside OneDrive). Those locks clear within a moment,
    so a few short retries are enough.
    """
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_BASE_DELAY_SECONDS * (2**attempt))


def _write_atomic(path: Path, data: bytes) -> None:
    """Write bytes to a temp file next to `path`, then swap it into place so readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        _replace_with_retry(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


# --- Nat Sci Core (single file) --------------------------------------------

def get_nat_sci_core_path() -> Path | None:
    """Path to the stored Nat Sci Core list, or None if nothing is saved."""
    p = DATA_DIR / NAT_SCI_CORE_FILENAME
    return p if p.exists() else None


def get_nat_sci_core_info() -> StoredFile | None:
    """Size/date info for the stored Nat Sci Core list, or None if nothing is saved."""
    p = get_nat_sci_core_path()
    return _stat_to_stored_file(NAT_SCI_CORE_FILENAME, p) if p else None


def save_nat_sci_core(data: bytes) -> StoredFile:
    """Save (or replace) the Nat Sci Core list. Callers validate the bytes first."""
    p = DATA_DIR / NAT_SCI_CORE_FILENAME
    _write_atomic(p, data)
    return _stat_to_stored_file(NAT_SCI_CORE_FILENAME, p)


def delete_nat_sci_core() -> bool:
    """Remove the stored Nat Sci Core list; True if there was one to remove."""
    p = DATA_DIR / NAT_SCI_CORE_FILENAME
    if p.exists():
        p.unlink()
        return True
    return False


# --- Section Master (single file) ------------------------------------------

def get_section_master_path() -> Path | None:
    """Path to the stored Section Master, or None if nothing is saved."""
    p = DATA_DIR / SECTION_MASTER_FILENAME
    return p if p.exists() else None


def get_section_master_info() -> StoredFile | None:
    """Size/date info for the stored Section Master, or None if nothing is saved."""
    p = get_section_master_path()
    return _stat_to_stored_file(SECTION_MASTER_FILENAME, p) if p else None


def save_section_master(data: bytes) -> StoredFile:
    """Save (or replace) the Section Master. Callers validate the bytes first."""
    p = DATA_DIR / SECTION_MASTER_FILENAME
    _write_atomic(p, data)
    return _stat_to_stored_file(SECTION_MASTER_FILENAME, p)


def delete_section_master() -> bool:
    """Remove the stored Section Master; True if there was one to remove."""
    p = DATA_DIR / SECTION_MASTER_FILENAME
    if p.exists():
        p.unlink()
        return True
    return False


# --- Historical evaluation CSVs (many, keyed by filename) ------------------

def list_history_files() -> list[StoredFile]:
    """Size/date info for every stored history CSV, sorted by filename."""
    d = _history_dir()
    return sorted(
        (_stat_to_stored_file(p.name, p) for p in d.iterdir() if p.is_file()),
        key=lambda f: f.name,
    )


def get_history_paths() -> list[Path]:
    """Paths of every stored history CSV, sorted, for POST /run to read."""
    d = _history_dir()
    return sorted(p for p in d.iterdir() if p.is_file())


def save_history_file(filename: str, data: bytes) -> StoredFile:
    """Save one history CSV under its own filename, replacing any stored file with the same name."""
    # Filenames come from the uploader's own file, not user-typed input, but
    # still only ever used as a single path segment -- strip any directory
    # components defensively before joining.
    safe_name = Path(filename).name
    p = _history_dir() / safe_name
    _write_atomic(p, data)
    return _stat_to_stored_file(safe_name, p)


def delete_history_file(filename: str) -> bool:
    """Remove one stored history CSV by filename; True if it existed."""
    safe_name = Path(filename).name
    p = _history_dir() / safe_name
    if p.exists():
        p.unlink()
        return True
    return False


def clear_all() -> None:
    """Used by tests only."""
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
