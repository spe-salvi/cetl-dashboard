# Portfolio Copy

> **WARNING: this tool WRITES to Canvas.** With *Dry run* unticked, it creates a
> **new course** for every portfolio it finds (`POST /api/v1/accounts/:id/courses`)
> and starts a **full content copy** into it (`POST /api/v1/courses/:id/content_migrations`).
> Nothing is deleted or changed in the source portfolios. There is no undo: unwanted
> copies have to be deleted by hand in Canvas. Running the same profile twice makes
> **duplicate** courses, unless *Overwrite* is ticked (Tenure & Promotion only): that
> **DELETES** courses already in the target sub-account whose code matches a new copy
> (`DELETE /api/v1/courses/:id?event=delete`). Runs always target the dashboard's live Canvas.

Portfolio Copy makes review copies of faculty portfolio courses that already exist in Canvas.
CETL staff run it once per review cycle. It has two **profiles**:

- **Faculty Awards**: copies *every* course in four department portfolio sub-accounts
  (HSS 213, Natural and Applied Science 215, Professional Programs 216, Theology and
  Philosophy 214) into sub-account **362**. By default the course code and name stay the same
  (`P-SMITH-PORT` stays `P-SMITH-PORT`); a run can swap the leading `P-` for a custom prefix.
- **Tenure & Promotion**: takes a list of faculty emails, finds each person's portfolio by
  searching the root account (1) for the part of the email before `@`, and copies it
  into sub-account **368**. By default the new code keeps its `P-` and adds `-R`
  (`P-SMITH-PORT` becomes `P-SMITH-PORT-R`); a run can swap the `P-` for a custom prefix,
  and `-R` is still added. The name gets ` R` added. With *Overwrite*, older review copies
  with the same new code are deleted once each new copy succeeds.

This is a different tool from **Portfolio Provisioning**, which creates the original portfolio courses.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token must be able to create courses and content migrations, and to delete courses in the target sub-account for Overwrite).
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

**First run:** **Creates courses in live Canvas.** Do a dry run first and check its planned copies.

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
| **Custom course code prefix** | Both profiles. Off by default: codes keep their `P-` prefix unchanged (Tenure & Promotion still adds `-R`). When ticked, a **Course code prefix** box appears, pre-filled with `P-`; whatever is typed replaces the leading `P-` (`FA27-` turns `P-SMITH-PORT` into `FA27-SMITH-PORT`; for Tenure & Promotion, `TP-` gives `TP-SMITH-PORT-R`). 1–20 letters, digits, `-`, `_` or `.`; include any trailing `-` yourself. Applies to this run only. |
| **Target account ID** | Sub-account the copies are created in. Pre-filled with the profile's default (362 / 368). Must be a positive whole number. Changing it applies to this run only. |
| **Overwrite** | Tenure & Promotion only. Off by default (behaves as before). When ticked, the tool first lists the courses that sit **directly** in the target sub-account (not its child sub-accounts). After each new copy is confirmed complete, it deletes the listed courses whose course code is **exactly** the new copy's code (case-sensitive; with a custom prefix, the custom code). Courses that match no new copy are left as they are. If a copy fails, its old courses are kept. Uses Canvas's normal delete, so an admin can restore a course from *Restore deleted courses*. A dry run lists the matches without deleting. |
| **Dry run** | On by default. Finds the portfolios and shows the planned copies, but writes nothing to Canvas. |
| **Type COPY to confirm** | Only shown when Dry run is off. A real run will not start until `COPY` is typed (case-insensitive). With Overwrite ticked the word is `OVERWRITE`. |

Output:

- **Progress card**: the latest progress line while running, then counts: *scanned*,
  *not found* (Tenure & Promotion only), *succeeded* and *failed*, plus *old deleted*
  (*old to delete* in a dry run) for Overwrite runs. If a source sub-account
  could not be listed, a warning names it, because none of its portfolios were copied.
- **Results table**: one row per portfolio: Email (Tenure & Promotion only), Source Code,
  Dest ID, Replaces (Overwrite runs: the old course IDs deleted, or to be deleted in a dry run),
  Status and Detail. Filter by text or status. 100 rows per page. In a dry run every
  found portfolio shows *Success* with no Dest ID.
- **Results xlsx** (`portfolio_copy_<first 8 chars of job id>.xlsx`): one sheet, *Portfolio Copy*,
  with columns `email, username, source_id, source_code, dest_id, success, error, deleted_ids`
  (`deleted_ids` is a comma-separated list).

If a course was created but its content copy then failed or timed out, the row is *Failed*,
**Dest ID holds the new (empty or partly copied) course**, and Detail says
`Created empty course <id> but the content copy failed: ...`. Delete or re-copy that course by hand.

In an Overwrite run, if the copy worked but an old course could not be deleted, the row is *Failed*,
Dest ID holds the new course, and Detail says `Copied into course <id>, but could not delete old
course(s) ...`. Delete those by hand.

## Safety guards

All of these are covered by tests:

1. **Dry run is the default** in the API schema (`dry_run: true`), in the service (`run()`),
   and on the form. Tests check that a dry run sends no POST/PUT/DELETE to Canvas, both at
   the service level and through the real API route.
2. **Typed confirmation**: the form requires `COPY` before a real run, and `OVERWRITE` before a
   real Overwrite run.
3. **Target validation**: `dest_account_id` must be greater than 0 (422 otherwise). The form
   also checks that it's a positive whole number. An override never changes the shared profile default.
   The same goes for `code_prefix`: checked on the form and in the API, rejected for a profile with no
   `default_code_prefix`, and applied to a copy of the profile for that run only.
4. **One target**: runs always use the dashboard's live Canvas client; a request has no environment
   field (an `env` sent by an old page is ignored).
5. **Request validation**: unknown profile → 422. Tenure & Promotion with no non-blank email → 422.
6. **Duplicate emails are copied once.**
7. **Per-portfolio failures are contained**: a 4xx/5xx, a failed or timed-out migration, or a
   network error after retries marks only that portfolio failed. A sub-account that can't be
   listed is skipped and reported. The rest of the run carries on.
8. **Copies are confirmed**: a copy only counts as succeeded once Canvas reports the migration
   `completed`. A `failed` state or a timeout (default 15 min) counts as failed.
9. **Cancel stops further writes**: Abort cancels the job, and no further courses are created after it.
10. **Target is checked first**: every run, dry runs included, starts with `GET /api/v1/accounts/:dest`.
    If Canvas says it doesn't exist, the run stops before reading or writing anything, with a plain
    message naming the sub-account and Canvas host. A Faculty Awards source sub-account that doesn't
    exist gets a plain warning.
11. **Overwrite deletes narrowly**: only Tenure & Promotion accepts it (422 / `ValueError` otherwise);
    only courses whose `account_id` is the target sub-account and whose code exactly equals a new
    copy's code are candidates; the source portfolio is never deleted; deletes happen only after
    that copy is confirmed `completed`; if the target can't be listed, the run fails before any write.

## API

All paths are under `/api/portfolio_copy`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/profiles` | List profiles (`key`, `label`, `source_mode`, `dest_sub_account_id`, `default_code_prefix`: `P-` for both, `code_suffix`: `-R` for Tenure & Promotion, `supports_overwrite`: true for Tenure & Promotion). No Canvas call. |
| POST | `` | Start a run. Body: `profile` (required), `dry_run` (default `true`), `emails` (required for `tenure_promotion`), `dest_account_id` (optional, > 0), `overwrite` (default `false`; only for profiles with `supports_overwrite`, else 422), `code_prefix` (optional; only for profiles with a `default_code_prefix`, else 422; 1–20 of `A-Z a-z 0-9 - _ .`). Returns `202 {job_id}`. |
| GET | `/{job_id}` | Job snapshot. `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Per-portfolio rows (409 until the job has succeeded). |
| GET | `/{job_id}/download` | Results xlsx (409 until the job has succeeded). |
| DELETE | `/{job_id}` | Cancel a running job (409 if it has already finished). |

## Configuration

| Variable | Default | Use |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | — | The **live** target (the dashboard's shared client, which also follows `CANVAS_ENV` if that is set). The token needs to be able to create courses and content migrations in the destination sub-accounts and read the source ones; Overwrite also needs permission to delete courses in the destination. |
| `PORTFOLIO_COPY_POLL_INTERVAL` | `2` | Seconds between checks on a running content migration. |
| `PORTFOLIO_COPY_TIMEOUT_SECONDS` | `900` | How long to wait for one migration before marking it failed. |

The source/destination sub-account IDs and the root account ID are **hard-coded in
`profiles.py`** on purpose (a wrong value creates courses in the wrong place, so changes go
through code review). Update them there when they change.

## How it works

1. `routes.start_run` validates the request (profile, emails, target account), applies
   any target-account override to a copy of the profile, and submits a background job.
2. `orchestration.run_portfolio_copy` builds the service on the shared (live) Canvas client.
3. `service.PortfolioCopyService.run` finds the source portfolios:
   - Faculty Awards: `GET /api/v1/accounts/:id/courses?per_page=100` for each source sub-account.
   - Tenure & Promotion: `GET /api/v1/accounts/1/courses?search_term=<username>&per_page=100`
     for each email. If several courses match, it prefers the one whose code is exactly `P-<username>`,
     otherwise it takes the first match. No match counts as *not found*.
   With Overwrite on, it first lists `GET /api/v1/accounts/:dest/courses?per_page=100` once and keeps
   the rows whose `account_id` is `:dest`, grouped by course code.
4. For each portfolio, one at a time, `_copy_one` works out the new code and name (and, with
   Overwrite, the old courses with that exact code). In a dry run it stops here.
5. **Write**: `POST /api/v1/accounts/:dest/courses` with `course[name]` and `course[course_code]`.
6. **Write**: `POST /api/v1/courses/:new_id/content_migrations` with
   `migration_type=course_copy_importer` and `settings[source_course_id]`.
7. Polls the migration's `progress_url` (`GET`) until `completed`, `failed`, or the timeout.
8. **Write (Overwrite only, after `completed`)**: `DELETE /api/v1/courses/:old_id?event=delete` for each
   matching old course; Canvas must answer `{"delete": true}`.
9. The job result is `{rows, summary}`. The page streams progress over SSE and fetches `/rows` when the job is done.

## Files

- `routes.py`: FastAPI router: validation, job submit, status/stream/rows/download/cancel, xlsx builder.
- `schemas.py`: request/response models (`StartRunIn`, `CopyResultOut`, `ProfileOut`, `JobCreated`).
- `orchestration.py`: runs the service on the shared client and turns the service's summary into the job result.
- `service.py`: `PortfolioCopyService`: finds portfolios for each source mode and copies them one by one.
- `canvas_ops.py`: the Canvas calls: list, search, create course, start a copy and poll it, and
  (Overwrite) list the target's own courses and delete a course.
- `profiles.py`: the two profiles: account IDs and code/name transforms.
- `models.py`: `Course`, `CopyResult`, `RunSummary` dataclasses.
- `config.py`: poll/timeout settings.
- `exceptions.py`: tool errors (`PortfolioNotFoundError`, `CourseCopyError`, ...).
- `metadata.py`: dashboard metadata dict.
- Frontend: `frontend/src/tools/portfolio_copy/`: `PortfolioCopyPage`, `PortfolioCopyForm`,
  `ProgressView`, `ResultsTable`, `usePortfolioCopy` (job hook plus profile loader).

## Testing

    .\.venv\Scripts\python.exe -m pytest tools/portfolio_copy tests/api/test_portfolio_copy_routes.py -m "not integration" -q -p no:cacheprovider

    cd frontend
    npx vitest run src/tools/portfolio_copy

## Known limitations / TODO


- **Not idempotent without Overwrite**: unless Overwrite is ticked (Tenure & Promotion only), nothing
  checks whether a review copy already exists, so a second run makes duplicates.
- Overwrite's code match is exact and case-sensitive, so an old copy whose code was edited by hand
  (or differs only in case) is not deleted. Check the dry run's Replaces column.
- **Cancel can't undo work already started**: cancelling stops further writes, but courses already
  created stay in Canvas. A content migration Canvas has already queued keeps running on Canvas's side.
  A course created just before the cancel has no row in the results.
- Portfolios are copied one at a time (each copy is polled to completion), so a big Faculty Awards run is slow.
- The Tenure & Promotion search falls back to the *first* search result when no code is exactly `P-<username>`,
  which could pick the wrong course if a username is a substring of another. Check the dry run's source codes.
- If Canvas's migration response has no `progress_url`, the copy is counted as succeeded without confirmation (logged as a warning).
- Result rows don't include the new course's name or code, only its ID.
