# Users Without SIS ID

Lists every Canvas user under an account who has no SIS ID, so CETL staff can
find manually created accounts, guest/test users, and SIS-sync gaps that need
cleanup or a fix in the SIS feed. Run it from the dashboard whenever you want a
current list; it is read-only and safe to run at any time. Because Canvas's
account-wide user list can miss an SIS ID that lives on a user's *secondary*
login, the report can optionally double-check each candidate against that
user's individual logins before calling them SIS-less.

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

4. Open <http://localhost:5173/users_without_sis_id>.

**First run:** Read-only.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `users_without_sis_id` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Open **Users Without SIS ID** in the dashboard (`/users_without_sis_id`).

Form inputs:

| Field | Default | Meaning |
|---|---|---|
| Account ID | blank | Canvas account to scan. Blank uses `CANVAS_ACCOUNT_ID`. Must be a positive whole number. |
| Verify against Logins API | on | For each candidate, fetch `/users/:id/logins` and drop anyone with an SIS ID on any login. One extra request per candidate — slower, but avoids false positives. |
| Concurrency | 20 | How many Logins lookups run at once (1–50). Only shown when verification is on. |

While it runs, the sidebar shows a progress bar (one step per candidate during
verification). When it finishes you get:

- **Summary** — users scanned and users without an SIS ID.
- **"Results may be unreliable"** — shown when *no* scanned user had an SIS ID,
  which almost always means the API token lacks permission to read SIS IDs.
- **"Some users could not be verified"** — shown when Canvas refused or failed
  the Logins lookup for some users. Those users are kept in the list (the
  account list said they have no SIS ID) but may have one on another login.
- **Results table** — name, login ID, email, created date, last login, and
  Canvas ID, sorted by sortable name, filterable by name/login/email, 100 per page.
- **Download Excel** — one sheet, "Users Without SIS ID", with columns Canvas ID,
  Name, Sortable Name, Login ID, Email, Created At, Last Login.

## API

Mounted at `/api/users_without_sis_id`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/users_without_sis_id` | Start a report. Body: `{account_id?, verify_logins?, concurrency?}`. Returns `202 {job_id}`; `422` on invalid input. |
| GET | `/api/users_without_sis_id/{job_id}` | Job snapshot (status, stats); the row list is collapsed to `row_count`. |
| GET | `/api/users_without_sis_id/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/api/users_without_sis_id/{job_id}/rows` | The user rows as JSON. `409` until the job has succeeded. |
| GET | `/api/users_without_sis_id/{job_id}/download` | The Excel report. `409` until the job has succeeded. |
| DELETE | `/api/users_without_sis_id/{job_id}` | Cancel a running job. `409` if it already finished. |

All job endpoints return `404` for an unknown job id.

The `result` stats are `total_scanned`, `without_sis_id`, `permission_warning`,
`verify_logins`, and `unverified` (users whose Logins lookup failed).

## Configuration

No tool-specific settings; it uses the shared Canvas settings:

| Env var | Used for |
|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or the `CANVAS_ENV`-selected `_TEST`/`_BETA`/`_PROD` pair) | Canvas API access. The token must be able to read users and their SIS IDs. |
| `CANVAS_ACCOUNT_ID` | Account scanned when the form's Account ID is blank. If it is unset and no account is given, the job fails with a config error. |

## How it works

This tool **only reads** from Canvas. It never changes users or logins.

1. `routes.start_audit` validates the body and submits
   `orchestration.run_users_without_sis_audit` to the shared `JobRegistry`.
2. `UsersWithoutSisService.list_users_without_sis` pages through
   `GET /api/v1/accounts/:account_id/users?include[]=last_login&include[]=email`
   and keeps every user with an empty `sis_user_id`. If not a single user has an
   SIS ID, it raises the permission warning (a `warning` event and
   `stats.permission_warning`). A failure here (bad token, unknown account)
   fails the job.
3. If verification is on, `verify_via_logins` calls
   `GET /api/v1/users/:id/logins` for each candidate (bounded by `concurrency`)
   and drops anyone with an SIS ID on any login. A `progress` event is sent after
   each user. If one user's lookup fails (403, 5xx after retries, network
   timeout), that user is kept, counted in `stats.unverified`, and named in a
   `warning` event; the run continues.
4. Rows are sorted by sortable name (case-insensitive) and returned with stats
   and run metrics as the job result.
5. `/rows` serves the rows to the table; `/download` builds the xlsx on demand
   with pandas + xlsxwriter.

## Files

- `routes.py` — FastAPI router (six endpoints) and the xlsx builder `_write_xlsx_to_buffer`.
- `schemas.py` — Pydantic request body (`AuditRequest`), `JobCreated`, and the `/rows` row model.
- `orchestration.py` — the job function: runs the service, emits events, builds stats.
- `service.py` — Canvas calls: the account user scan and the per-user Logins check.
- `models.py` — `UserRecord`, one flagged user (nulls from Canvas become empty strings).
- `tests/unit/` — service and orchestration tests against a mocked Canvas (`httpx.MockTransport`).
- `frontend/src/tools/users_without_sis_id/` — `UsersPage`, `UsersForm`, `ProgressView`,
  `ResultsTable`, and the `useUsersReport` hook, each with a Vitest file.
- `tests/api/test_users_without_sis_id_routes.py` — route contract tests.

## Testing

Backend (from the repo root):

    .\.venv\Scripts\python.exe -m pytest tools/users_without_sis_id tests/api/test_users_without_sis_id_routes.py -m "not integration" -q -p no:cacheprovider

Frontend (from `frontend/`):

    npx vitest run src/tools/users_without_sis_id

## Known limitations / TODO

- The whole account user list is loaded into memory before filtering; very large
  accounts make one long paginated scan before any progress is shown.
- Unverified users are only identified by Canvas id in the warning event; the
  results table and Excel file don't mark which rows are unverified.
- "No SIS ID" means an empty `sis_user_id`; users whose SIS ID is set but stale
  or wrong are not detected.
- The permission warning is a heuristic (zero SIS IDs seen) and would also fire
  on an account that genuinely has no SIS-linked users.
