"""
Reads a PM-supplied Excel sheet of professor/department pairs into
ProvisionRequests, and writes a results report back out after a batch
run.

Input format (header row required, column order doesn't matter):
    Professor   | Department | User ID Override | Sub Account ID Override
    John Smith  | History    |                   |
    jsmith@x.edu| Hist       |                   |

By default, 'Professor' accepts the same range Canvas's own user
search accepts — name, SIS user ID, username/login, or email; no
client-side parsing of which kind it is, it's passed straight through
to search_users() (see service.py's resolve_professor). 'Department'
is fuzzy-matched against the sub-account tree, same as the
single-hire path.

Pass professor_mode="id" / department_mode="id" to read_requests() to
change what those two columns mean for the WHOLE sheet instead: every
row's Professor column is a raw Canvas user ID and/or every row's
Department column is a raw sub-account ID, skipping search/fuzzy
resolution entirely for that column.

The two override columns are separate from *_mode and still work
regardless of it — they're for mixing a few known-ID rows into an
otherwise name-based sheet (or vice versa) without changing the mode
for the whole file, and are the way to re-run rows that came back
needs_review from a previous pass, once a candidate's been picked
from the report.

read_requests()/write_report() are ported near-verbatim from the
reference's ``app/excel_io.py``. write_report_to_buffer() is new here:
it builds the same color-coded workbook in memory (openpyxl Workbook,
no disk I/O), for the download route (see routes.py), which must not
require a temp file. write_report() is kept as a thin
disk-writing wrapper around it for CLI/test convenience.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Literal

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from tools.portfolio_provisioning.ids import to_canvas_id
from tools.portfolio_provisioning.models import ProvisionRequest, ProvisionResult

# Header matching is case-insensitive and ignores surrounding
# whitespace, but otherwise exact — no fuzzy matching on the header
# row itself, only on cell values in the Department column.
_PROFESSOR_HEADERS = {"professor"}
_DEPARTMENT_HEADERS = {"department"}
_USER_OVERRIDE_HEADERS = {"user id override", "user_id_override"}
_SUB_ACCOUNT_OVERRIDE_HEADERS = {"sub account id override", "sub_account_id_override"}

ColumnMode = Literal["search", "id"]


def _normalize(s: object) -> str:
    """Lower-case and trim a header cell so header matching ignores case and stray spaces."""
    return str(s).strip().lower() if s is not None else ""


def _to_id(value: object, column_label: str, row_num: int) -> int:
    """Coerce a cell value to a Canvas ID, with row context in the error message."""
    try:
        return to_canvas_id(value, f"the {column_label} column")
    except ValueError:
        raise ValueError(
            f"Row {row_num}: '{value}' in the {column_label} column isn't a valid Canvas ID."
        )


def read_requests(
    path_or_buffer,
    professor_mode: ColumnMode = "search",
    department_mode: ColumnMode = "search",
) -> tuple[list[ProvisionRequest], list[str]]:
    """
    Read the first worksheet's header row to locate the Professor and
    Department columns (required) and the two override columns
    (optional), then build one ProvisionRequest per non-blank row.

    professor_mode/department_mode control how the Professor/
    Department column values are interpreted for every row — "search"
    (default) treats them as search terms/department names as usual;
    "id" treats them as raw Canvas user IDs / sub-account IDs and
    routes them straight to user_id_override/sub_account_id_override,
    skipping resolution. An explicit override column value (if
    present) always wins over *_mode="id" for that row.

    Returns (requests, skipped) — skipped is a list of one-line
    descriptions for rows left out of `requests` because Professor
    and/or Department was blank (e.g. "Row 5: blank Department"), so
    a caller can tell the PM their sheet had gaps instead of those
    rows just silently not showing up anywhere. A blank query is never
    sent to Canvas.

    Raises ValueError if the required columns aren't found, if the
    sheet has a header row but no data rows at all, or if an
    "id"-mode column's value isn't a valid Canvas ID.

    `path_or_buffer` may be a path (str/Path) or a file-like object
    (e.g. io.BytesIO of an uploaded file) — openpyxl accepts both.
    """
    try:
        wb = load_workbook(path_or_buffer, data_only=True)
    except Exception as exc:  # zipfile.BadZipFile, openpyxl InvalidFileException, ...
        raise ValueError(
            "The uploaded file couldn't be read as an Excel workbook (.xlsx)."
        ) from exc
    ws = wb.active

    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if header_row is None:
        raise ValueError("The uploaded sheet has no header row.")

    col_index: dict[str, int] = {}
    for i, cell in enumerate(header_row):
        name = _normalize(cell)
        if name in _PROFESSOR_HEADERS:
            col_index["professor"] = i
        elif name in _DEPARTMENT_HEADERS:
            col_index["department"] = i
        elif name in _USER_OVERRIDE_HEADERS:
            col_index["user_override"] = i
        elif name in _SUB_ACCOUNT_OVERRIDE_HEADERS:
            col_index["sub_account_override"] = i

    missing = {"professor", "department"} - col_index.keys()
    if missing:
        raise ValueError(
            f"The uploaded sheet is missing required column(s): {', '.join(sorted(missing))}. "
            f"Expected a header row with 'Professor' and 'Department' columns."
        )

    requests: list[ProvisionRequest] = []
    skipped: list[str] = []
    for row_num, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not row or len(row) <= max(col_index.values()):
            continue

        professor = row[col_index["professor"]]
        department = row[col_index["department"]]
        if not professor or not department:
            blank = []
            if not professor:
                blank.append("Professor")
            if not department:
                blank.append("Department")
            skipped.append(f"Row {row_num}: blank {' and '.join(blank)}")
            continue

        user_override = None
        if "user_override" in col_index:
            raw = row[col_index["user_override"]]
            user_override = _to_id(raw, "User ID Override", row_num) if raw not in (None, "") else None
        if user_override is None and professor_mode == "id":
            user_override = _to_id(professor, "Professor", row_num)

        sub_account_override = None
        if "sub_account_override" in col_index:
            raw = row[col_index["sub_account_override"]]
            sub_account_override = _to_id(raw, "Sub Account ID Override", row_num) if raw not in (None, "") else None
        if sub_account_override is None and department_mode == "id":
            sub_account_override = _to_id(department, "Department", row_num)

        requests.append(
            ProvisionRequest(
                professor_query=str(professor).strip(),
                department_query=str(department).strip(),
                user_id_override=user_override,
                sub_account_id_override=sub_account_override,
            )
        )

    if not requests and not skipped:
        raise ValueError("The uploaded sheet has a header row but no data rows to process.")
    if not requests:
        raise ValueError(
            f"The uploaded sheet has {len(skipped)} row(s), but every one is missing a "
            f"Professor and/or Department value — nothing to process."
        )

    return requests, skipped


_HEADER_FILL = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
_STATUS_FILLS = {
    "success": PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid"),
    "failed": PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid"),
    "needs review": PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid"),
}
_FONT = "Arial"


def _status_label(result: ProvisionResult) -> str:
    """Map a ProvisionResult to the report's status word: success, failed or needs review."""
    if result.needs_review:
        return "needs review"
    return "success" if result.success else "failed"


def build_report_workbook(results: list[ProvisionResult]) -> Workbook:
    """
    Build a per-row results report: input professor/department, what
    was actually resolved, the new course code/ID (once created), and
    status/error — color-coded so a PM can scan for anything needing
    a second pass. Returns the Workbook in memory; callers save it to
    disk or stream it (see write_report / write_report_to_buffer).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"

    headers = [
        "Professor (input)", "Department (input)", "Status",
        "Resolved User", "Resolved Department", "Course Code",
        "Course ID", "Detail",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(name=_FONT, bold=True)
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center")

    for result in results:
        status = _status_label(result)
        resolved_user = result.user.name if result.user else ""
        resolved_dept = result.sub_account.name if result.sub_account else ""
        detail = result.error or ""
        if result.candidates:
            detail = f"{detail}\nCandidates: {'; '.join(result.candidates)}" if detail else \
                f"Candidates: {'; '.join(result.candidates)}"
        row = [
            result.request.professor_query,
            result.request.department_query,
            status,
            resolved_user,
            resolved_dept,
            result.course_code or "",
            result.course_id or "",
            detail,
        ]
        ws.append(row)
        fill = _STATUS_FILLS[status]
        for cell in ws[ws.max_row]:
            cell.font = Font(name=_FONT)
            cell.fill = fill
        ws[ws.max_row][7].alignment = Alignment(wrap_text=True, vertical="top")

    ws.freeze_panes = "A2"
    widths = [22, 22, 14, 22, 26, 18, 12, 50]
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = width

    return wb


def write_report_to_buffer(results: list[ProvisionResult]) -> io.BytesIO:
    """Build the color-coded results report and return it as an in-memory buffer — no disk I/O."""
    wb = build_report_workbook(results)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def build_report_workbook_from_rows(report_rows: list[dict]) -> Workbook:
    """
    Same color-coded report as build_report_workbook(), built from the
    plain-dict "report rows" a completed job stashes on job.result
    (see orchestration.py) rather than from ProvisionResult objects —
    a job's result must be JSON-serializable, so ProvisionResult
    instances never live there. Each dict has the keys:
    professor_query, department_query, status ("success" | "failed" |
    "needs review"), resolved_user, resolved_department, course_code,
    course_id, detail.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"

    headers = [
        "Professor (input)", "Department (input)", "Status",
        "Resolved User", "Resolved Department", "Course Code",
        "Course ID", "Detail",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(name=_FONT, bold=True)
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center")

    for r in report_rows:
        status = r.get("status", "failed")
        row = [
            r.get("professor_query", ""),
            r.get("department_query", ""),
            status,
            r.get("resolved_user", ""),
            r.get("resolved_department", ""),
            r.get("course_code", ""),
            r.get("course_id", ""),
            r.get("detail", ""),
        ]
        ws.append(row)
        fill = _STATUS_FILLS.get(status, _STATUS_FILLS["failed"])
        for cell in ws[ws.max_row]:
            cell.font = Font(name=_FONT)
            cell.fill = fill
        ws[ws.max_row][7].alignment = Alignment(wrap_text=True, vertical="top")

    ws.freeze_panes = "A2"
    widths = [22, 22, 14, 22, 26, 18, 12, 50]
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = width

    return wb


def write_report_from_rows_to_buffer(report_rows: list[dict]) -> io.BytesIO:
    """In-memory xlsx buffer built from report_rows — the download route's actual on-demand-from-job-result path, no disk I/O."""
    wb = build_report_workbook_from_rows(report_rows)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def write_report(results: list[ProvisionResult], path: str | Path) -> None:
    """Disk-writing convenience wrapper around build_report_workbook(), kept for CLI/test use — the API download route uses write_report_to_buffer() instead."""
    build_report_workbook(results).save(path)
