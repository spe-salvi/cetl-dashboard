"""
Pydantic request/response models for the portfolio_provisioning API.

Two flows, matching the reference's CLI/web modes:

- Single: POST /api/portfolio_provisioning/single. Fast enough to
  answer synchronously — no job/SSE needed. If resolution is
  ambiguous, responds with status="ambiguous_professor"/
  "ambiguous_department" and a candidate list instead of an HTTP
  error; the frontend re-POSTs with an override once the user picks
  one.
- Batch: POST /api/portfolio_provisioning submits a background job
  (JobRegistry/SSE, same shape as every other tool in this monorepo),
  since a spreadsheet of rows can take a while and the frontend wants
  live progress.

Ported from the reference's ``api/models.py``, adapted: no ``env``
field anywhere — this tool uses the shared, process-wide CANVAS_ENV
switch, same convention as delete_inactive/publish_courses.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class CandidateOut(BaseModel):
    """One disambiguation candidate: a display label and the real Canvas ID (user ID for professor candidates, sub-account ID for department candidates) to send back as an override."""

    label: str
    id: int


class SingleProvisionRequest(BaseModel):
    """Body of POST /single. dry_run defaults to True so nothing is written to Canvas unless the caller opts in."""

    professor: str
    department: str
    dry_run: bool = True
    user_id_override: Optional[int] = None
    sub_account_id_override: Optional[int] = None


class SingleProvisionResponse(BaseModel):
    """Outcome of POST /single: success/failed, or ambiguous with a list of candidates to pick from."""

    status: str  # "success" | "failed" | "ambiguous_professor" | "ambiguous_department"
    professor_query: str
    department_query: str
    resolved_user: Optional[str] = None
    resolved_department: Optional[str] = None
    course_code: Optional[str] = None
    course_id: Optional[int] = None
    error: Optional[str] = None
    candidates: list[CandidateOut] = Field(default_factory=list)


class JobCreated(BaseModel):
    """Response to a batch upload: the ID of the background job to follow."""

    job_id: str


class BatchRowOut(BaseModel):
    """One row of GET /{job_id}/rows: a spreadsheet row's outcome as shown in the results table."""

    professor_query: str
    department_query: str
    status: str  # "success" | "failed" | "needs_review"
    resolved_user: Optional[str] = None
    resolved_department: Optional[str] = None
    course_code: Optional[str] = None
    course_id: Optional[int] = None
    error: Optional[str] = None
    candidates: list[str] = Field(default_factory=list)
    # Parallel to `candidates` (real Canvas IDs, same order) and which
    # field they're for — lets the frontend offer an actual picker for
    # a needs_review row instead of just printing the candidates as
    # text. Both empty/None unless status == "needs_review".
    candidate_ids: list[int] = Field(default_factory=list)
    ambiguous_field: Optional[str] = None  # "professor" | "department"
