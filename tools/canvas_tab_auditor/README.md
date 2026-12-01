# Canvas Tab Auditor

Answers "which courses have tool X in their course navigation?" across one or
more terms. CETL staff run it when they need to know where an LTI tool or
built-in tab (LockDown Browser, Zoom, BigBlueButton, ...) shows up, for example
before a tool rollout or retirement. It checks every course in the given terms
and produces an on-screen table plus an Excel report.

**Read-only:** this tool never writes to Canvas. It only makes GET requests.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID`.
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/canvas_tab_auditor>.

**First run:** Read-only. One term is a quick first run.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `canvas_tab_auditor` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/canvas_tab_auditor`** ("Canvas Tab Auditor").

Form inputs:

- **Tool / tab name**: the tab label exactly as it appears in course
  navigation. Matching is exact and case-sensitive. "Zoom" does not match
  "zoom" or "Zoom Meetings".
- **Terms**: pick one or more terms by name (for example "Spring 2027") from
  the dropdown; each appears as a chip you can remove. At least one is
  required. The form sends the numeric term IDs.
- **Concurrency** (under "advanced options", default 20, range 1–100): how
  many courses are checked at the same time. Lower it if Canvas is under load.

While it runs, a progress bar updates about every 5% of courses. When it
finishes you get:

- Summary counts: courses checked, courses with the tool, courses without it,
  errors, and the success rate. The success rate is the share of courses
  checked without error. It is not the share that have the tool.
- A filterable, paginated table with one row per course. Status is **Yes**,
  **No**, or **Error**.
- **Download Excel**: `canvas_tab_audit_<tool_name>_<job id prefix>.xlsx`, with
  a `Summary` sheet plus `Enabled`, `Disabled`, and `Errors` sheets. A sheet
  with no rows is left out. Rows are sorted by course name.

## API

All paths are under `/api/canvas_tab_auditor`.

| Method | Path | Purpose |
|---|---|---|
| POST | `` | Start an audit. Body: `{tool_name, term_ids, concurrency?}`. Returns `202 {job_id}`; `422` on invalid input |
| GET | `/{job_id}` | Job status snapshot; result `rows` collapsed to `row_count` |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, then `result` / `error` / `cancelled` |
| GET | `/{job_id}/rows` | Finished rows as JSON (`409` until the job succeeds) |
| GET | `/{job_id}/download` | Excel report (`409` until the job succeeds) |
| DELETE | `/{job_id}` | Cancel a running audit (`409` if it already finished) |

Unknown job IDs return `404` on every endpoint.

## Configuration

The tool has no settings of its own. It uses the shared settings from
`elearning_shared.config`:

| Env var | Use |
|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or the `CANVAS_ENV`-selected pair) | Canvas connection, injected via `get_canvas` |
| `CANVAS_ACCOUNT_ID` | The account whose courses are listed. Required |

Per-request: `concurrency` (default 20).

## How it works

1. `routes.start_audit` validates the body (`schemas.AuditRequest`) and
   submits `orchestration.run_tab_audit` to the shared `JobRegistry`.
2. `TabAuditService.list_courses` fetches **every** course in the account
   with `GET /api/v1/accounts/{CANVAS_ACCOUNT_ID}/courses?per_page=100`
   (all pages, no workflow-state filter, so unpublished, concluded, and
   deleted courses are included). It then keeps only the courses whose
   `enrollment_term_id` is in `term_ids`. Missing SIS ID, name, or code
   become `N/A` / `Unknown` / `N/A`.
3. `TabAuditService.audit_courses` checks each course with
   `GET /api/v1/courses/{id}/tabs` (all pages). At most `concurrency`
   checks run at once, under an `asyncio.Semaphore`. A course counts as
   **Yes** if any tab's `label` equals the tool name exactly. If the
   check fails (a Canvas 4xx/5xx, a rate limit, or a network timeout,
   after the shared client's retries) that course becomes an **Error**
   row. The rest of the audit carries on.
4. The orchestrator emits a progress event about every 5% of courses,
   computes `AuditStats`, sorts the rows by course name, and returns
   `{rows, stats, metrics}` as the job result.
5. `routes._write_xlsx_to_buffer` builds the Excel file on demand when
   `/download` is called.

Nothing is cached. This is a one-shot bulk scan.

## Files

- `routes.py`: FastAPI router and the Excel report builder.
- `schemas.py`: request/response Pydantic models.
- `orchestration.py`: `run_tab_audit`, the job function (progress, stats, sorting).
- `service.py`: `TabAuditService`, which lists courses and does the concurrent per-course tab checks.
- `models.py`: `ToolStatus`, `CourseInfo`, `AuditResult`, `AuditStats`.
- `tests/unit/`: service, orchestration, and model tests (Canvas faked with `httpx.MockTransport`).
- `tests/api/test_canvas_tab_auditor_routes.py`: router contract tests.
- `frontend/src/tools/canvas_tab_auditor/`: page, form, progress view, results table, the `useTabAudit` hook, and their Vitest tests.

## Testing

    .\.venv\Scripts\python.exe -m pytest tools/canvas_tab_auditor tests/api/test_canvas_tab_auditor_routes.py -m "not integration" -q -p no:cacheprovider

    cd frontend
    npx vitest run src/tools/canvas_tab_auditor

## Known limitations / TODO

- **Hidden tabs count as "Yes".** Canvas returns tabs that are hidden from
  students (`hidden: true`) to an admin token, and the check only compares
  labels. A tool that is installed but turned off in a course's navigation
  is therefore reported as present. Confirm whether this is the intended
  meaning before relying on "Yes" to mean "visible to students".
- Every course in the account is listed and then filtered by term on our
  side. For a large account this is slow. Canvas's `enrollment_term_id`
  query parameter (one call per term) would avoid that.
- Sorting by course name is case-sensitive (uppercase names sort before
  lowercase ones).
- Job results live in memory only and disappear when the server restarts.
