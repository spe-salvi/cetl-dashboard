# Portfolio Provisioning

Creates the faculty portfolio course for a newly hired professor. CETL staff
run it when new faculty join: given the professor (name, email, username or
SIS ID) and their department, it finds the professor in Canvas, finds the
department's sub-account under the portfolio account, creates a course named
`<Name>'s Portfolio` with code and SIS ID `P-<login id>` in that sub-account
(Canvas's account-level Course Template fills in the content), and enrolls
the professor as an active teacher. One hire can be done from a form, or many
at once from an Excel sheet. This is the origin course that **Portfolio Copy**
later copies into review sub-accounts.

> **This tool WRITES to Canvas.** Outside dry run, each successful row
> creates a course (`POST /accounts/:id/courses`) and a teacher enrollment
> (`POST /courses/:id/enrollments`). Nothing is ever deleted or changed.
> Dry run is the default everywhere (the form checkbox, the `/single` body,
> and the batch upload field); you must untick it to write.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token must be able to create courses and enroll users).
3. Also needed:
   - The portfolio account IDs are hard-coded in `config.py` (see Configuration).
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/portfolio_provisioning>.

**First run:** **Creates courses in Canvas.** Try one new hire first. To practise against Canvas beta instead of live, set `CANVAS_ENV=beta` with `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env` and restart the backend; remove `CANVAS_ENV` again afterwards.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `portfolio_provisioning` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/portfolio_provisioning`**. Two tabs:

**Single hire**
- *Professor*: anything Canvas's user search accepts (name, email, login, SIS ID).
- *Department*: the department's name; it is fuzzy-matched against the
  sub-accounts under the portfolio account.
- *Dry run* (on by default): resolves both and shows the course code it would
  create, without writing.
- If more than one professor or department matches, the form lists the
  candidates; clicking one re-submits with that exact Canvas ID. Picks are
  remembered until you edit an input, so a professor pick survives a
  following department question.
- Result card: resolved professor, department, course code, and (live runs)
  the new course ID, or the error.

**Batch**
- *Excel file* (.xlsx): header row with `Professor` and `Department` (any
  order, any case). Optional `User ID Override` / `Sub Account ID Override`
  columns (or `user_id_override` / `sub_account_id_override`) pin a row to
  exact Canvas IDs.
- *Professor column is a*: search term (default) or Canvas user ID.
- *Department column is a*: department name (default) or sub-account ID.
- *Dry run* (on by default).
- Rows with a blank Professor or Department are skipped and listed.
  Ambiguous rows are never guessed: they come back as **needs review** with
  the candidates, which you can put into the override columns and re-run.
- Output: live progress, a summary (total / succeeded / needs review /
  failed / skipped), a filterable results table, and a colour-coded xlsx
  report (sheet `Results`: Professor (input), Department (input), Status,
  Resolved User, Resolved Department, Course Code, Course ID, Detail).
- *Abort* cancels the run (see limitations).

## API

All under `/api/portfolio_provisioning`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/single` | Resolve (and unless `dry_run`, create) one portfolio. Body: `professor`, `department`, `dry_run` (default true), optional `user_id_override`, `sub_account_id_override`. Returns `status` = `success` / `failed` / `ambiguous_professor` / `ambiguous_department` with candidates. |
| POST | `` | Multipart upload: `file`, `dry_run` (default true), `professor_mode` and `department_mode` (`search` or `id`). Starts a job, returns `{job_id}` (202). 422 for a bad file, missing columns, invalid IDs or an unknown mode. |
| GET | `/{job_id}` | Job snapshot; `rows` collapsed to `row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `warning` (skipped rows), `progress` per row, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Result rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/skipped` | Descriptions of skipped blank rows (409 until the job succeeds). |
| GET | `/{job_id}/download` | xlsx report (409 until the job succeeds). |
| DELETE | `/{job_id}` | Cancel a running job (409 if already finished). |

## Configuration

Hardcoded in `config.py` on purpose (a wrong value would create courses in
the wrong place, so changes go through code review):

| Name | Value | Meaning |
|---|---|---|
| `PORTFOLIO_ROOT_ACCOUNT_ID` | `212` | Account whose sub-account tree holds the departments. Courses are only ever created inside this tree. |
| `ROOT_ACCOUNT_ID` | `1` | Account searched for professors (a new hire isn't under the portfolio account yet). |

Environment:

| Variable | Default | Meaning |
|---|---|---|
| `PORTFOLIO_PROVISIONING_MATCH_THRESHOLD` | `90.0` | Minimum fuzzy score (0-100) for a department match. |
| `CANVAS_ENV`, `CANVAS_BASE_URL`, `CANVAS_TOKEN` (and `_TEST`/`_BETA`/`_PROD` variants) | — | Shared Canvas connection for the whole dashboard; this tool has no per-request environment choice. |

## How it works

1. **Read input.** Single: the request body. Batch: `excel_io.read_requests`
   finds the header columns, applies the ID modes / override columns, and
   splits out blank rows as "skipped".
2. **Load the department tree** once per run:
   `GET /api/v1/accounts/212/sub_accounts?recursive=true&per_page=100`.
3. **Resolve the professor** for each row: with a user ID override,
   `GET /api/v1/users/:id`; otherwise
   `GET /api/v1/accounts/1/users?search_term=…&per_page=100`. 0 results =
   failed, 1 = resolved, 2+ = needs review (single: ambiguous_professor).
4. **Resolve the department**: with a sub-account override, the ID must be
   in the tree from step 2 or the row fails (safety guard: no course is ever
   created outside the portfolio account). Otherwise the name is fuzzy-matched
   (rapidfuzz WRatio); matches under the threshold are dropped; one clear
   winner (or a lead of 5+ points) resolves, ties are needs review.
5. **Build the course code** `P-<login_id lower-cased>` (email domain
   stripped). No login ID on file = failed.
6. **Dry run stops here** and reports success with the course code.
7. **Live run — WRITES:** `POST /api/v1/accounts/:sub_account_id/courses`
   with `course[name]`, `course[course_code]` and
   `course[sis_course_id]` = the code, then
   `POST /api/v1/courses/:id/enrollments` as an active `TeacherEnrollment`.
   Because the SIS ID must be unique, Canvas refuses to create a second
   portfolio for the same login; that row is reported as failed.
8. Any Canvas error (4xx, 5xx after retries, network failure) is reported on
   that row and the batch moves on. Rows run one at a time.

## Files

- `routes.py` — FastAPI router: `/single`, batch upload, job status/stream/rows/skipped/download/cancel.
- `orchestration.py` — batch job body: runs the service over all rows, emits progress, builds rows/stats/report rows.
- `service.py` — `ProvisioningService`: professor/department resolution, the override guard, dry run vs create+enroll.
- `canvas_ops.py` — the five Canvas calls (tree, user search, user lookup, create course, enroll).
- `matching.py` — fuzzy department matching and the "confident" rule.
- `excel_io.py` — reads the input sheet; writes the colour-coded xlsx report.
- `config.py` — account IDs, match threshold, course code/name builders.
- `models.py` — dataclasses: `SubAccount`, `UserCandidate`, `ProvisionRequest`, `ProvisionResult`.
- `schemas.py` — Pydantic request/response models for the API.
- `exceptions.py` — not-found / ambiguous / create / enroll errors.
- `ids.py` — `to_canvas_id`, coercing spreadsheet cells to Canvas IDs.
- `metadata.py` — dashboard metadata dict (description, required permissions).
- Frontend: `frontend/src/tools/portfolio_provisioning/` — page, forms, progress, results table, `usePortfolioProvisioning.js` hooks.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/portfolio_provisioning tests/api/test_portfolio_provisioning_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/portfolio_provisioning
```

Canvas is faked with `httpx.MockTransport`; no test touches a real Canvas.

## Known limitations / TODO

- **Cancel is immediate, not row-atomic.** Abort stops the job at whatever
  Canvas call is in flight; no later rows run. If that happens between the
  course create and the enrollment, the course exists without its teacher.
  Check the last row being processed in Canvas after aborting a live run.
- **Dry run doesn't detect an existing portfolio.** It reports success even
  if `P-<login>` already exists; the live run then fails that row on the
  duplicate SIS ID.
- If the enrollment fails after the course was created, the row is
  `failed` but shows the new course ID — the course needs a teacher added
  by hand (re-running will fail on the duplicate SIS ID).
- No confirmation dialog before a live run; the dry-run checkbox is the only
  guard in the UI.
- Batch rows are processed sequentially (no concurrency), which is slow for
  very large sheets.
- `models.RunSummary` and `excel_io.write_report` / `write_report_to_buffer`
  are carried over from the reference project and unused by the API.
