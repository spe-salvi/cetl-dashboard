"""
report_store.py

Persistent storage for the university's official approved-accommodations
report (the "gold standard"), so it is uploaded once -- BEFORE auditing --
and every audit compares Canvas against it automatically instead of
asking for the file again after each run.

LAYOUT
------
    {DATA_DIR}/
        approved_report.xlsx    the uploaded workbook, byte-for-byte
        approved_report.json    sidecar: original filename, upload time,
                                and the parse stats shown in the UI

The workbook is validated (header layout, readable xlsx) BEFORE it
replaces whatever is stored, so a bad upload never destroys a good
report. Parsing is cached in-process by file mtime: reconciling is run on
every audit, and re-reading a few thousand rows each time is wasted work.

Single dashboard process, rare admin-driven writes -- same assumptions as
tools/lpi_management/storage.py (atomic replace, no file locking).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

from elearning_shared import paths

from tools.accommodations_audit.gold_standard import (
    GoldStandardLoadResult,
    load_gold_standard,
)

DATA_DIR = paths.tool_data_dir("accommodations_audit", "ACCOMMODATIONS_AUDIT_DATA_PATH")
REPORT_FILENAME = "approved_report.xlsx"
META_FILENAME = "approved_report.json"

# (mtime_ns, parsed) for the stored file; invalidated by any save/delete.
_parse_cache: tuple[int, GoldStandardLoadResult] | None = None


@dataclass
class ReportInfo:
    """What the sidecar JSON records about the stored report; shown in the dashboard's report panel."""

    filename: str
    uploaded_at: str  # ISO 8601, UTC
    size_bytes: int
    total_rows: int
    approved_rows: int
    canvas_relevant_rows: int
    unparseable_course_rows: int


def _report_path() -> Path:
    """Where the stored workbook lives (looked up each call so tests can move DATA_DIR)."""
    return DATA_DIR / REPORT_FILENAME


def _meta_path() -> Path:
    """Where the JSON sidecar lives."""
    return DATA_DIR / META_FILENAME


def _write_atomic(path: Path, data: bytes) -> None:
    """Write to a temp file beside *path*, then swap it in, so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_report(filename: str, data: bytes) -> ReportInfo:
    """
    Validate and store *data* as the current report, replacing any previous one.

    Raises ``GoldStandardFormatError`` (or an openpyxl error) if the file
    is not a readable accommodations report; in that case nothing stored
    is changed.
    """
    global _parse_cache

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # Not NamedTemporaryFile: on Windows an open temp file cannot be reopened
    # by name, so write it, close it, parse it, then remove it.
    fd, tmp_name = tempfile.mkstemp(suffix=".xlsx", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        parsed = load_gold_standard(Path(tmp_name))  # validates the layout
    finally:
        Path(tmp_name).unlink(missing_ok=True)

    info = ReportInfo(
        filename=Path(filename).name or REPORT_FILENAME,
        uploaded_at=datetime.now(timezone.utc).isoformat(),
        size_bytes=len(data),
        total_rows=parsed.total_rows,
        approved_rows=parsed.approved_rows,
        canvas_relevant_rows=parsed.canvas_relevant_rows,
        unparseable_course_rows=parsed.unparseable_course_rows,
    )
    _write_atomic(_report_path(), data)
    _write_atomic(_meta_path(), json.dumps(asdict(info)).encode("utf-8"))
    _parse_cache = None
    return info


def get_info() -> ReportInfo | None:
    """The stored report's details, or None if nothing is stored or the sidecar is unreadable."""
    if not _report_path().exists() or not _meta_path().exists():
        return None
    try:
        return ReportInfo(**json.loads(_meta_path().read_text(encoding="utf-8")))
    except (ValueError, TypeError):
        return None


def load_stored() -> GoldStandardLoadResult | None:
    """Parsed stored report, or None if nothing is stored."""
    global _parse_cache
    path = _report_path()
    if not path.exists():
        return None
    mtime = path.stat().st_mtime_ns
    if _parse_cache is not None and _parse_cache[0] == mtime:
        return _parse_cache[1]
    parsed = load_gold_standard(path)
    _parse_cache = (mtime, parsed)
    return parsed


def delete_report() -> bool:
    """Remove the stored workbook and sidecar. True if anything was there to remove."""
    global _parse_cache
    _parse_cache = None
    removed = False
    for p in (_report_path(), _meta_path()):
        if p.exists():
            p.unlink()
            removed = True
    return removed
