# MS LTI Report

Finds which courses in a Canvas term still use the Microsoft OneNote (Class
Notebook) or Office 365 LTI integrations. CETL staff run it when they need to
know where those tools are in use, for example before changing or retiring the
Microsoft integration, or to contact affected instructors. It checks three
places in each course: visible navigation tabs, module items, and
external-tool assignments. The output is one row per course and detected
usage type.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID` (or type the account on the form).
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/ms_lti_report>.

**First run:** Read-only. One term. The form's **Beta** option needs `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env`.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `ms_lti_report` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/ms_lti_report`** ("MS LTI Report").

Form inputs:

| Field | Required | Notes |
|---|---|---|
| Account ID | no | Canvas account to list courses from. Blank uses `CANVAS_ACCOUNT_ID`. |
| Term | yes | Canvas term, picked by name (e.g. "Spring 2027"). |
| Canvas instance | no | `Live` (default) or `Beta`. Beta is greyed out unless the beta credentials are configured. |
| Concurrency | no | Courses scanned at once, 1–100. Blank uses `MS_LTI_MAX_WORKERS` (default 20). |

While it runs, a progress bar shows "Scanned N/M course(s)". When it finishes, a
summary shows **courses scanned**, **courses with matches** and **types found**.
The results table lists each course's SIS ID with one detected type per row.
You can filter it by course or by type, and download it as Excel
(`ms_lti_report_<job>.xlsx`, one sheet named `MS LTI Usage`, columns
`sis_course_id` and `type_name`).

Detected types:

| Type | Where it's found | Rule |
|---|---|---|
| OneNote Tab | Course navigation | Public (student-visible) tab whose label contains "class notebook" or "onenote" |
| Office Tab | Course navigation | Public tab whose label contains "office 365" |
| OneNote Item | Module items | `ExternalTool` item whose URL contains "onenote" |
| Office Item | Module items | `ExternalTool` item whose URL contains "office" |
| OneNote Assignment | Assignments | External-tool submission type, launch URL contains "onenote" |
| Office Assignment | Assignments | External-tool submission type, launch URL contains "office365" |

All matching is case-insensitive.

## API

Mounted at `/api/ms_lti_report`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/config` | `{beta_configured}`: whether beta Canvas credentials are set |
| POST | `` (root) | Start a scan. Body: `{term_id, account_id?, env?: "live"\|"beta", concurrency?: 1–100}`. Returns `202 {job_id}`. |
| GET | `/{job_id}` | Job snapshot (status, stats; rows collapsed to `row_count`) |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled` |
| GET | `/{job_id}/rows` | Full result rows as JSON (409 until the job succeeds) |
| GET | `/{job_id}/download` | Excel report (409 until the job succeeds) |
| DELETE | `/{job_id}` | Cancel a running scan (409 if already finished) |

## Configuration

| Env var | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | required | Live Canvas (shared settings) |
| `CANVAS_ACCOUNT_ID` | required if the form leaves Account ID blank | Account whose courses are listed |
| `CANVAS_BASE_URL_BETA`, `CANVAS_TOKEN_BETA` | unset | Beta Canvas. Needed only when `env=beta`; without them the Beta option is disabled and a beta job fails with a config error. |
| `MS_LTI_MAX_WORKERS` | `20` | Default concurrency. Non-numeric or < 1 falls back to 20. |

## How it works

**Read-only: this tool never writes to Canvas.** It only issues GET requests.

1. The route validates the request (`term_id` required, `env` must be live/beta,
   concurrency 1–100) and submits `run_ms_lti_report` as a background job.
2. The orchestrator picks the Canvas client. For live it uses the shared
   client. For beta it builds a client from the beta credentials that reuses
   the shared connection pool and cache.
3. It lists the term's courses with
   `GET /api/v1/accounts/:account_id/courses?enrollment_term_id=:term_id`.
4. Each course is scanned concurrently, at most `concurrency` at a time. For each course
   `service.scan_course` fetches three surfaces in parallel:
   - `GET /api/v1/courses/:id/tabs`
   - `GET /api/v1/courses/:id/modules`, then `GET /api/v1/courses/:id/modules/:module_id/items` per module
   - `GET /api/v1/courses/:id/assignments`
5. The detection rules above turn each surface into a set of type names.
   A course gets one row per distinct type, sorted by name.
6. A course that fails (e.g. Canvas 403/500) is logged, reported as a
   `warning` event, and counted in `stats.courses_failed`. The rest of the
   batch continues. One progress event is emitted per course.
7. The result is `{rows, stats, metrics}`, where `stats` holds `env`,
   `term_id`, `courses_found`, `types_found`, `courses_with_matches` and
   `courses_failed`. If nothing matched, a warning is emitted.

## Files

- `routes.py`: FastAPI router: config, start, status, stream, rows, xlsx download, cancel.
- `schemas.py`: Pydantic request/response models (`MsLtiRequest`, `JobCreated`, `MsLtiRowResponse`).
- `orchestration.py`: job body: resolves live/beta client, lists courses, fans out scans, builds stats.
- `service.py`: detection rules and per-course Canvas fetches (`scan_course`).
- `config.py`: `MsLtiSettings`: beta credentials and `MS_LTI_MAX_WORKERS`.
- `tests/unit/`: unit tests for config, service and orchestration.
- `frontend/src/tools/ms_lti_report/`: React page (`MsLtiPage`), form, progress view, results table, and the `useMsLtiReport` hook.

## Testing

Backend (from the repo root):

    .\.venv\Scripts\python.exe -m pytest tools/ms_lti_report tests/api/test_ms_lti_report_routes.py -m "not integration" -q -p no:cacheprovider

Frontend (from `frontend/`):

    npx vitest run src/tools/ms_lti_report

## Known limitations / TODO

- Rows are keyed by the course's **SIS ID**. A course without one shows a blank
  course cell (a dash in the table), which makes it hard to identify. The
  Canvas course id and name are not included in the output.
- Courses that failed to scan are only reported as warning events and a count.
  The page doesn't show the warnings and the Excel file doesn't list those
  courses, so a non-zero `courses_failed` currently only shows in the job
  snapshot or the logs.
- The detection rules are plain substring checks carried over from the
  reference tool. "Office Item" matches any external-tool URL containing
  "office", so it may flag non-Microsoft tools whose URL contains that word.
- Module items are fetched one module at a time within a course, so courses
  with many modules are the slowest part of a scan.
- Only the enrollment term filter is applied to the course listing. Deleted,
  concluded and unpublished courses are included or excluded according to
  Canvas's defaults for that endpoint.
