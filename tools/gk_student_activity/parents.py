"""
Parent and guardian emails for the report, from a Slate export kept on disk.

Admissions exports every Partnership student who ever applied in Slate (not
just the Chesterton schools, and not limited to one term) with their mom,
dad and legal-guardian emails. The file has no student id, so students are
matched by email: the report row's Canvas email against the file's
"FUS Email" column first, then its personal "Email" column. Only students
already in the report get parent emails; everyone else in the file is
ignored.

The file is uploaded once on the page and kept in
``<data dir>/gk_student_activity/`` (see ``elearning_shared.paths``), the
same way lpi_management keeps its Section Master. It holds family contact
data: never commit it.

A student who appears on several rows (one per application) gets every
distinct email from all of them, joined with "; ". Cells without an "@"
(e.g. a bare surname) are dropped; anything else is kept as Slate has it,
typos included, so staff can see what's on file.
"""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from elearning_shared import paths

DATA_DIR = paths.tool_data_dir("gk_student_activity", "GK_ACTIVITY_DATA_PATH")
FILE_STEM = "parents"
ALLOWED_SUFFIXES = (".xlsx", ".csv")

# Student email columns in match order: the FUS address is what Canvas has,
# the personal one covers students whose FUS address is blank in Slate.
STUDENT_EMAIL_COLUMNS = ("fus email", "email")
# Report field -> the file's column header (compared case-insensitively).
PARENT_COLUMNS = {
    "mom_email": "mom email",
    "dad_email": "dad email",
    "guardian_email": "legal guardian email",
}
SEPARATOR = "; "


class ParentFileError(ValueError):
    """The uploaded file can't be read, or is missing the expected columns."""


@dataclass
class ParentFileInfo:
    """What the page shows about the stored file."""

    filename: str
    size_bytes: int
    uploaded_at: str  # ISO 8601, UTC
    student_count: int


@dataclass
class ParentLookup:
    """Parent emails keyed by lower-cased student email, one dict per match column."""

    by_fus_email: dict[str, dict[str, str]]
    by_personal_email: dict[str, dict[str, str]]
    student_count: int  # distinct students with at least one email to match on

    def find(self, student_email: str | None) -> dict[str, str] | None:
        """Parent emails for one student, by their Canvas email; None if the file doesn't have them."""
        key = (student_email or "").strip().lower()
        if not key:
            return None
        return self.by_fus_email.get(key) or self.by_personal_email.get(key)


def _read_table(data: bytes, filename: str):
    """Read the upload into a DataFrame of strings with lower-cased, trimmed headers."""
    import pandas as pd

    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ParentFileError("Upload an .xlsx or .csv file.")
    try:
        if suffix == ".csv":
            df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, encoding="utf-8-sig")
        else:
            df = pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False)
    except Exception as e:  # pandas raises many types for a bad file
        raise ParentFileError(f"Couldn't read the file: {e}") from e
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df


def _emails(cell) -> list[str]:
    """The cell's email, or [] if it's blank or has no "@"."""
    value = str(cell or "").strip()
    return [value] if "@" in value else []


def parse(data: bytes, filename: str) -> ParentLookup:
    """Parse an uploaded parent file into a lookup. Raises ParentFileError if it isn't usable."""
    df = _read_table(data, filename)
    student_cols = [c for c in STUDENT_EMAIL_COLUMNS if c in df.columns]
    parent_cols = {field: col for field, col in PARENT_COLUMNS.items() if col in df.columns}
    if not student_cols or not parent_cols:
        raise ParentFileError(
            "The file needs a student email column (FUS Email or Email) and at least one of "
            "Mom Email, Dad Email, Legal Guardian Email."
        )

    # Collect emails per student first, keyed by FUS email when there is one
    # so a student's rows merge even if their personal email differs.
    collected: dict[str, dict[str, list[str]]] = {}
    keys_for: dict[str, tuple[str, str]] = {}
    for record in df.to_dict("records"):
        fus = str(record.get("fus email", "")).strip().lower()
        personal = str(record.get("email", "")).strip().lower()
        fus = fus if "@" in fus else ""
        personal = personal if "@" in personal else ""
        ident = fus or personal
        if not ident:
            continue
        found = collected.setdefault(ident, {field: [] for field in PARENT_COLUMNS})
        keys_for.setdefault(ident, (fus, personal))
        for field, col in parent_cols.items():
            for email in _emails(record.get(col)):
                if email.lower() not in (e.lower() for e in found[field]):
                    found[field].append(email)

    by_fus: dict[str, dict[str, str]] = {}
    by_personal: dict[str, dict[str, str]] = {}
    for ident, found in collected.items():
        joined = {field: SEPARATOR.join(found[field]) for field in PARENT_COLUMNS}
        fus, personal = keys_for[ident]
        if fus:
            by_fus[fus] = joined
        if personal:
            # Siblings can share a personal email; the first student keeps it.
            by_personal.setdefault(personal, joined)
    return ParentLookup(by_fus_email=by_fus, by_personal_email=by_personal, student_count=len(collected))


def attach(rows: list[dict], lookup: ParentLookup | None) -> tuple[int, int]:
    """
    Add ``mom_email``/``dad_email``/``guardian_email`` to each report row in
    place (empty when there's no match or no file). Returns (students
    matched, students not matched), counting each student once.
    """
    matched: set[str] = set()
    unmatched: set[str] = set()
    for row in rows:
        found = lookup.find(row.get("email")) if lookup else None
        for field in PARENT_COLUMNS:
            row[field] = (found or {}).get(field, "")
        student = row.get("sis_user_id") or row.get("email") or row["sortable_name"]
        (matched if found else unmatched).add(student)
    return len(matched), len(unmatched)


# --- Storage -----------------------------------------------------------------

def _stored_path() -> Path | None:
    """The stored file, whichever allowed suffix it was saved with."""
    for suffix in ALLOWED_SUFFIXES:
        p = DATA_DIR / f"{FILE_STEM}{suffix}"
        if p.exists():
            return p
    return None


def _original_name_path() -> Path:
    """Sidecar file holding the uploaded file's original name, for the page."""
    return DATA_DIR / f"{FILE_STEM}.name"


def save(data: bytes, filename: str) -> ParentFileInfo:
    """Validate and store the upload, replacing any earlier one. Raises ParentFileError if unusable."""
    lookup = parse(data, filename)
    suffix = Path(filename).suffix.lower()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    delete()
    target = DATA_DIR / f"{FILE_STEM}{suffix}"
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise
    _original_name_path().write_text(Path(filename).name, encoding="utf-8")
    return _info(target, lookup)


def _info(path: Path, lookup: ParentLookup) -> ParentFileInfo:
    """Build the page's description of a stored file."""
    st = path.stat()
    name_file = _original_name_path()
    return ParentFileInfo(
        filename=name_file.read_text(encoding="utf-8") if name_file.exists() else path.name,
        size_bytes=st.st_size,
        uploaded_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        student_count=lookup.student_count,
    )


def load() -> ParentLookup | None:
    """Parse the stored file, or None if nothing is stored."""
    p = _stored_path()
    return parse(p.read_bytes(), p.name) if p else None


def info() -> ParentFileInfo | None:
    """Describe the stored file, or None if nothing is stored."""
    p = _stored_path()
    return _info(p, parse(p.read_bytes(), p.name)) if p else None


def delete() -> bool:
    """Remove the stored file; True if there was one."""
    removed = False
    for suffix in ALLOWED_SUFFIXES:
        p = DATA_DIR / f"{FILE_STEM}{suffix}"
        if p.exists():
            p.unlink()
            removed = True
    _original_name_path().unlink(missing_ok=True)
    return removed
