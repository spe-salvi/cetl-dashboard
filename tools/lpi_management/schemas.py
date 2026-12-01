"""schemas.py — response models for lpi_management's single synchronous endpoint."""

from __future__ import annotations

from pydantic import BaseModel


class StoredFileOut(BaseModel):
    """One persisted input file's identity + metadata (see storage.py)."""

    name: str
    size_bytes: int
    uploaded_at: str


class RunSummary(BaseModel):
    """Returned as the ``X-Lpi-Summary`` JSON header alongside the zip download (see routes.py)."""

    request_list_rows: int
    gaming_rows: int
    online_rows: int
    on_ground_rows: int
    multi_instructor_sections: int
    multi_instructor_rows: int
