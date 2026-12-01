"""
Plain dataclasses for download_course_content.

Ported from the reference's ``app/models.py`` with no logic changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class Course:
    """The few Canvas course fields this tool needs: id, name and course code (used in the .imscc filename)."""

    id: int
    name: str
    course_code: str


@dataclass
class ExportResult:
    """The outcome of exporting one course: the downloaded file on success, or an error message on failure."""

    course: Course
    path: Optional[Path] = None    # None if the export failed
    error: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        """True if the export produced a downloaded file (path is set), False if it failed."""
        return self.path is not None
