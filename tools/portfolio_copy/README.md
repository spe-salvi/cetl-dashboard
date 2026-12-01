# Portfolio Copy

> **WARNING: this tool WRITES to Canvas.** With *Dry run* unticked, it creates a
> **new course** for every portfolio it finds (`POST /api/v1/accounts/:id/courses`)
> and starts a **full content copy** into it (`POST /api/v1/courses/:id/content_migrations`).
> Nothing is deleted or changed in the source portfolios. There is no undo: unwanted
> copies have to be deleted by hand in Canvas. Running the same profile twice makes
> **duplicate** courses. Unlike most tools, the Canvas instance (live / beta / test)
> is **chosen per run on the form**, so check the Environment pill before a real run.

Portfolio Copy makes review copies of faculty portfolio courses that already exist in Canvas.
CETL staff run it once per review cycle. It has two **profiles**:

- **Faculty Awards**: copies *every* course in four department portfolio sub-accounts
  (HSS 213, Natural and Applied Science 215, Professional Programs 216, Theology and
  Philosophy 214) into sub-account **362**. The new course code swaps a leading `P-`
  for `FA-` (`P-SMITH-PORT` becomes `FA-SMITH-PORT`). The name stays the same.
- **Tenure & Promotion**: takes a list of faculty emails, finds each person's portfolio by
  searching the root account (1) for the part of the email before `@`, and copies it
  into sub-account **368**. The new code drops the first two characters and adds `-R`
  (`P-SMITH-PORT` becomes `SMITH-PORT-R`). The name gets ` R` added.

This is a different tool from **Portfolio Provisioning**, which creates the original portfolio courses.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token must be able to create courses and content migrations). The **Beta** and **Test** options on the form need `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` and `CANVAS_BASE_URL_TEST` / `CANVAS_TOKEN_TEST`.
3. Also needed:
   - The sub-account IDs are hard-coded in `profiles.py` (see Configuration).
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/portfolio_copy>.

**First run:** **Creates courses in Canvas.** Choose **Beta** on the form for a first try.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `portfolio_copy` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **Portfolio Copy** (`/portfolio_copy`).

| Input | Meaning |
|---|---|
| **Profile** | Faculty Awards or Tenure & Promotion (loaded from `GET /profiles`). |
| **Faculty emails** | Tenure & Promotion only. One per line. Blank lines and repeats (ignoring case) are skipped. |
| **Target account ID** | Sub-account the copies are created in. Pre-filled with the profile's default (362 / 368). Must be a positive whole number. Changing it applies to this run only. |
| **Environment** | Live, Beta or Test. Beta/Test are greyed out unless their URL and token are set on the server. |
| **Dry run** | On by default. Finds the portfolios and shows the planned copies, but writes nothing to Canvas. |
| **Type COPY to confirm** | Only shown when Dry run is off. A real run will not start until `COPY` is typed (case-insensitive). |

Output:

- **Progress card**: the latest progress line while running, then counts: *scanned*,
  *not found* (Tenure & Promotion only), *succeeded* and *failed*. If a source sub-account
  could not be listed, a warning names it, because none of its portfolios were copied.
- **Results table**: one row per portfolio: Email (Tenure & Promotion only), Source Code,
  Dest ID, Status and Detail. Filter by text or status. 100 rows per page. In a dry run every
  found portfolio shows *Success* with no Dest ID.
- **Results xlsx** (`portfolio_copy_<first 8 chars of job id>.xlsx`): one sheet, *Portfolio Copy*,
  with columns `email, username, source_id, source_code, dest_id, success, error`.

If a course was created but its content copy then failed or timed out, the row is *Failed*,
**Dest ID holds the new (empty or partly copied) course**, and Detail says
`Created empty course <id> but the content copy failed: ...`. Delete or re-copy that course by hand.

## Safety guards

All of these are covered by tests:

1. **Dry run is the default** in the API schema (`dry_run: true`), in the service (`run()`),
   and on the form. Tests check that a dry run sends no POST/PUT/DELETE to Canvas, both at
   the service level and through the real API route.
2. **Typed confirmation**: the form requires `COPY` before a real run.
3. **Target validation**: `dest_account_id` must be greater than 0 (422 otherwise). The form
   also checks that it's a positive whole number. An override never changes the shared profile default.
4. **Environment validation**: `env` must be `live`, `beta` or `test`. Choosing beta/test
   without `CANVAS_BASE_URL_*`/`CANVAS_TOKEN_*` returns 422 before any job starts.
   It never falls back to live.
5. **Request validation**: unknown profile → 422. Tenure & Promotion with no non-blank email → 422.
6. **Duplicate emails are copied once.**
7. **Per-portfolio failures are contained**: a 4xx/5xx, a failed or timed-out migration, or a
   network error after retries marks only that portfolio failed. A sub-account that can't be
   listed is skipped and reported. The rest of the run carries on.
8. **Copies are confirmed**: a copy only counts as succeeded once Canvas reports the migration
   `completed`. A `failed` state or a timeout (default 15 min) counts as failed.
9. **Cancel stops further writes**: Abort cancels the job, and no further courses are created after it.

## API

All paths are under `/api/portfolio_copy`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/profiles` | List profiles (`key`, `label`, `source_mode`, `dest_sub_account_id`). No Canvas call. |
| GET | `/config` | `{beta_configured, test_configured}`. |
| POST | `` | Start a run. Body: `profile` (required), `dry_run` (default `true`), `env` (default `live`), `emails` (required for `tenure_promotion`), `dest_account_id` (optional, > 0). Returns `202 {job_id}`. |
| GET | `/{job_id}` | Job snapshot. `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Per-portfolio rows (409 until the job has succeeded). |
| GET | `/{job_id}/download` | Results xlsx (409 until the job has succeeded). |
| DELETE | `/{job_id}` | Cancel a running job (409 if it has already finished). |

## Configuration

| Variable | Default | Use |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | — | The **live** target (the dashboard's shared client, which also follows `CANVAS_ENV` if that is set). The token needs to be able to create courses and content migrations in the destination sub-accounts and read the source ones. |
| `CANVAS_BASE_URL_BETA`, `CANVAS_TOKEN_BETA` | unset | Needed to pick **Beta** on the form. |
| `CANVAS_BASE_URL_TEST`, `CANVAS_TOKEN_TEST` | unset | Needed to pick **Test** on the form. |
| `PORTFOLIO_COPY_POLL_INTERVAL` | `2` | Seconds between checks on a running content migration. |
| `PORTFOLIO_COPY_TIMEOUT_SECONDS` | `900` | How long to wait for one migration before marking it failed. |

The source/destination sub-account IDs and the root account ID are **hard-coded in
`profiles.py`** on purpose (a wrong value creates courses in the wrong place, so changes go
through code review). Update them there when they change.

## How it works

1. `routes.start_run` validates the request (profile, emails, env, target account), applies
   any target-account override to a copy of the profile, and submits a background job.
2. `orchestration.run_portfolio_copy` picks the Canvas client: the shared one for live, or a
   new client for beta/test that borrows the shared connection pool.
3. `service.PortfolioCopyService.run` finds the source portfolios:
   - Faculty Awards: `GET /api/v1/accounts/:id/courses?per_page=100` for each source sub-account.
   - Tenure & Promotion: `GET /api/v1/accounts/1/courses?search_term=<username>&per_page=100`
     for each email. If several courses match, it prefers the one whose code is exactly `P-<username>`,
     otherwise it takes the first match. No match counts as *not found*.
4. For each portfolio, one at a time, `_copy_one` works out the new code and name. In a dry run it stops here.
5. **Write**: `POST /api/v1/accounts/:dest/courses` with `course[name]` and `course[course_code]`.
6. **Write**: `POST /api/v1/courses/:new_id/content_migrations` with
   `migration_type=course_copy_importer` and `settings[source_course_id]`.
7. Polls the migration's `progress_url` (`GET`) until `completed`, `failed`, or the timeout.
8. The job result is `{rows, summary}`. The page streams progress over SSE and fetches `/rows` when the job is done.

## Files

- `routes.py`: FastAPI router: validation, job submit, status/stream/rows/download/cancel, xlsx builder.
- `schemas.py`: request/response models (`StartRunIn`, `CopyResultOut`, `ProfileOut`, `JobCreated`).
- `orchestration.py`: picks the Canvas client for the env and turns the service's summary into the job result.
- `service.py`: `PortfolioCopyService`: finds portfolios for each source mode and copies them one by one.
- `canvas_ops.py`: the Canvas calls: list, search, create course, start a copy and poll it.
- `profiles.py`: the two profiles: account IDs and code/name transforms.
- `models.py`: `Course`, `CopyResult`, `RunSummary` dataclasses.
- `config.py`: beta/test credentials and poll/timeout settings; `is_env_configured`.
- `exceptions.py`: tool errors (`PortfolioNotFoundError`, `CourseCopyError`, ...).
- `metadata.py`: dashboard metadata dict.
- Frontend: `frontend/src/tools/portfolio_copy/`: `PortfolioCopyPage`, `PortfolioCopyForm`,
  `ProgressView`, `ResultsTable`, `usePortfolioCopy` (job hook plus profile/config loader).

## Testing

    .\.venv\Scripts\python.exe -m pytest tools/portfolio_copy tests/api/test_portfolio_copy_routes.py -m "not integration" -q -p no:cacheprovider

    cd frontend
    npx vitest run src/tools/portfolio_copy

## Known limitations / TODO

- **Not idempotent**: nothing checks whether a review copy already exists, so a second run makes duplicates.
- **Cancel can't undo work already started**: cancelling stops further writes, but courses already
  created stay in Canvas. A content migration Canvas has already queued keeps running on Canvas's side.
  A course created just before the cancel has no row in the results.
- Portfolios are copied one at a time (each copy is polled to completion), so a big Faculty Awards run is slow.
- The Tenure & Promotion search falls back to the *first* search result when no code is exactly `P-<username>`,
  which could pick the wrong course if a username is a substring of another. Check the dry run's source codes.
- If Canvas's migration response has no `progress_url`, the copy is counted as succeeded without confirmation (logged as a warning).
- Result rows don't include the new course's name or code, only its ID.
