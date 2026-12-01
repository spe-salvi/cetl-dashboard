"""
Pydantic models for the FastAPI layer.

These are the API contract types — separate from the internal audit
domain models to keep the HTTP layer decoupled from business logic.
"""

from __future__ import annotations

from enum import Enum
from typing import Any
from pydantic import BaseModel, Field

class EngineChoice(str, Enum):
    """Which quiz engine(s) to audit: New Quizzes, Classic Quizzes, or both."""

    new     = "new"
    classic = "classic"
    all     = "all"

class AccommodationTypeChoice(str, Enum):
    """
    Accommodation types the CAS comparison may check (the ones the CAS
    report can approve). Extra attempts and date extensions are not here:
    they're the stand-alone extensions report (``ExtensionsRequest``).
    """

    extra_time  = "extra_time"
    split_test  = "split_test"
    spell_check = "spell_check"

class AuditRequest(BaseModel):
    """Scope parameters for a new audit run."""
    term:   str | None = Field(None, description="Term ID or name")
    course: str | None = Field(None, description="Course ID, name, code, or SIS ID")
    quiz:   str | None = Field(None, description="Quiz ID or title (requires course)")
    user:   str | None = Field(None, description="User ID, name, or SIS user ID")
    sweep_term: bool = Field(
        False,
        description=(
            "With only a term given and a stored report, audit EVERY course in "
            "the term (finds accommodations in courses the report never "
            "mentions) instead of just the report's courses."
        ),
    )
    engine: EngineChoice = EngineChoice.all
    types:  list[AccommodationTypeChoice] = Field(
        default_factory=lambda: list(AccommodationTypeChoice),
        description="Accommodation types to evaluate",
    )

class ExtensionsRequest(BaseModel):
    """Scope for the stand-alone extensions & additional-attempts report (no CAS report involved)."""
    term:   str | None = Field(None, description="Term ID or name")
    course: str | None = Field(None, description="Course ID, name, code, or SIS ID")
    quiz:   str | None = Field(None, description="Quiz ID or title (requires course)")
    user:   str | None = Field(None, description="User ID, name, or SIS user ID")
    engine: EngineChoice = EngineChoice.all

class JobCreated(BaseModel):
    """Response to POST: the id to stream, poll, and download with."""

    job_id: str
    message: str = "Audit job started"

class AuditRowResponse(BaseModel):
    """A single row in the audit output, safe for JSON serialisation."""
    course_id:           int | None
    quiz_id:             int | None
    user_id:             int | None
    item_id:             int | None
    engine:              str | None
    accommodation_type:  str | None
    has_accommodation:   bool
    details:             dict[str, Any]
    completed:           bool | None
    attempts_left:       int | None
    enrollment_term_id:  int | None
    term_name:           str | None
    course_name:         str | None
    course_code:         str | None
    sis_course_id:       str | None
    quiz_title:          str | None
    quiz_due_at:         str | None
    quiz_lock_at:        str | None
    user_name:           str | None
    sis_user_id:         str | None

class ReconciliationFindingResponse(BaseModel):
    """One comparison between an approved accommodation and Canvas's actual state."""
    kind:               str
    accommodation_type: str
    student_id:         str
    student_name:       str | None
    course_key:         str | None
    course_id:          int | None
    course_name:        str | None
    quiz_id:            int | None
    quiz_title:         str | None
    request_id:         str | None
    note:                str | None

class ReconciliationSummaryResponse(BaseModel):
    """Count of findings by kind (mirrors reconciliation.ReconciliationSummary)."""

    approved_canvas_relevant: int
    ok:                       int
    missing:                  int
    extra:                    int
    ambiguous_course:         int
    unmatched_student:        int
    course_not_in_scope:      int
    possible_match:           int = 0

class GoldStandardLoadStatsResponse(BaseModel):
    """How many report rows were read, approved, and relevant to Canvas."""

    total_rows:              int
    approved_rows:           int
    canvas_relevant_rows:    int
    unparseable_course_rows: int

class ReconciliationScopeResponse(BaseModel):
    """What part of the report this comparison covered, and what was left out."""
    mode:                       str
    report_rows_total:          int
    report_rows_compared:       int
    report_rows_out_of_scope:   int
    unresolved_course_keys:     list[str] = []

class ReportInfoResponse(BaseModel):
    """The stored approved-accommodations report (see report_store.py)."""
    filename:                str
    uploaded_at:             str
    size_bytes:              int
    total_rows:              int
    approved_rows:           int
    canvas_relevant_rows:    int
    unparseable_course_rows: int

class ReconciliationResponse(BaseModel):
    """Body of the /reconcile and /reconciliation endpoints: findings, counts, report stats and scope."""

    findings:          list[ReconciliationFindingResponse]
    summary:           ReconciliationSummaryResponse
    gold_standard_load: GoldStandardLoadStatsResponse
    scope:             ReconciliationScopeResponse | None = None
    report_filename:   str | None = None
