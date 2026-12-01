# Delete Inactive Enrollments

> **WARNING: this tool PERMANENTLY DELETES Canvas enrollments.**
> With *Dry run* unticked, it sends `DELETE /api/v1/courses/:course_id/enrollments/:id?task=delete`
> for every targeted enrollment. Canvas has no undo for this. The only way back is
> to re-import the **rollback CSV** through Canvas SIS Import. Always do a dry run
> first, download its rollback CSV, and check it before a real run.
> The Canvas instance it hits (live / beta / test) is set for the whole dashboard
> by `CANVAS_ENV`. You cannot choose it per run, so check which one the server is on.

This tool clears out **inactive** enrollments (every role: students, teachers, TAs,
observers, designers) from the courses in one "term", where a term is a sub-session
defined in `term_config.py` (for example *Fall 2026 — Main Campus* or
*Summer 2026 — GT On-Ground Session 1*). CETL staff run it once each sub-session's
add/drop period is over, so dropped students and staff no longer show in course rosters.
An optional *cutoff* turns it into a narrower "catch-up" run that only targets
enrollments that went inactive before a given date.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token must be allowed to delete enrollments), `CANVAS_ACCOUNT_ID`. **`CANVAS_ENV` decides which Canvas instance gets the deletions**; check it before every real run.
3. Also needed:
   - Check `term_config.py` is current for this academic year (see Configuration).
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/delete_inactive>.

**First run:** **Permanently deletes enrollments.** Leave *Dry run* ticked, download the rollback CSV and check it before ever unticking it. To practise against Canvas beta instead of live, set `CANVAS_ENV=beta` with `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env` and restart the backend; remove `CANVAS_ENV` again afterwards.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `delete_inactive` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **Delete Inactive Enrollments** (`/delete_inactive`).

Form inputs:

| Input | Meaning |
|---|---|
| **Term** | One of the configured term keys (loaded from `GET /terms`). A note appears when the term also sweeps student-org courses (sub-account 204). |
| **Concurrency** | Number of Canvas requests in flight at once, 1–50 (default 20). |
| **Advanced → Cutoff** | Optional. ISO 8601 date or datetime, e.g. `2026-05-12` or `2026-05-12T17:00:00-04:00`. When set, only enrollments whose Canvas `updated_at` is **strictly before** the cutoff are targeted. A date or time with no offset is read as America/New_York. |
| **Dry run** | On by default. Fetches and filters, writes nothing to Canvas. |
| **Type DELETE to confirm** | Only appears when Dry run is off. The form will not submit a real deletion until `DELETE` is typed (case-insensitive). |

Output:

- **Progress card**: a scan progress bar, then (for a real run) a delete progress bar, any warnings, and the final counts: courses, found, targeted, skipped, and either *would delete* (dry run) or *deleted* / *failed*.
- **Results table**: one row per targeted enrollment (course, SIS course ID, SIS user ID, SIS section, role, status, detail). You can filter it by text or status, and it pages 100 rows at a time. Status is *Would delete*, *Deleted* or *Failed*.
- **Rollback CSV** (`rollback_<term>_<DRYRUN|run>_<jobid>.csv`): a Canvas SIS-import enrollments file (`user_id, role, section_id, status=inactive`, UTF-8 with BOM, every field quoted). It has one row for every targeted enrollment, including any whose deletion failed. A dry run gives you the same file as a preview.
- **Audit xlsx** (`delete_inactive_<term>_<DRYRUN|run>_<jobid>.xlsx`): every targeted row with its outcome. The sheet is named *Dry Run Preview* or *Deletion Results*.

Skipped enrollments are logged on the server only. They do not appear in any download.

## Safety guards

Every one of these is covered by unit or route tests:

1. **Dry run is the default** in the API schema, in the orchestrator (a missing `dry_run` counts as a dry run), and in the form.
2. **The form requires typed confirmation** (`DELETE`) before a real run.
3. **Up-front validation**: an unknown term key or an unparseable cutoff is rejected with HTTP 422 before any job starts.
4. **Only `inactive` enrollments are targeted.** The Canvas query asks for `state[]=inactive`, and each enrollment is checked again on the client in case Canvas's filter changes.
5. **Nothing is deleted unless it can be restored.** An enrollment without both `sis_user_id` and `sis_section_id` is skipped, because the rollback CSV could not bring it back.
6. **The cutoff can only narrow the target set.** `updated_at < cutoff` proves the enrollment went inactive before the cutoff. An enrollment with no `updated_at` is never targeted while a cutoff is set.
7. **Courses are filtered by term rules** (SIS-ID prefix, `-OL-2` suffix, GT `-T1-`/`-T2-` sub-sessions, course-number range), so one sub-term's run should not touch another's courses. Sub-account courses with no SIS ID are skipped.
8. **A failed scan never leads to deletions.** All courses are scanned before any delete is sent, so a Canvas error during the scan fails the job with nothing deleted.
9. **Per-enrollment failures are contained.** If one DELETE is rejected, that row is marked *Failed* with the error, and the other deletions still run.
10. **Stale config warning**: if `term_config.py`'s `LAST_REVIEWED` date is more than 364 days old, every run shows a warning.

## API

All paths are under `/api/delete_inactive`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/terms` | List configured term keys (`key`, `label`, `include_orgs`). Static, makes no Canvas call. |
| POST | `` | Start a run. Body: `term_key` (required), `dry_run` (default `true`), `cutoff` (optional), `concurrency` (1–50, default 20). Returns `202 {job_id}`. Returns 422 for an unknown term, a bad cutoff, or a value out of range. |
| GET | `/{job_id}` | Job snapshot. `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress` (`phase` = `scan` / `scanned` / `delete`), `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Targeted-enrollment rows (409 until the job has succeeded). |
| GET | `/{job_id}/rollback` | Rollback CSV (409 if the job is not finished, failed, or targeted nothing). |
| GET | `/{job_id}/download` | Audit xlsx (409 until the job has succeeded). |
| DELETE | `/{job_id}` | Cancel a running job (409 if it has already finished). |

## Configuration

The tool has no `config.py` of its own. It uses the shared settings:

| Variable | Use |
|---|---|
| `CANVAS_ENV` | Optional `test` / `beta` / `prod`. Picks the matching `CANVAS_BASE_URL_*` / `CANVAS_TOKEN_*` pair. **This decides which Canvas instance gets the deletions.** |
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Used when `CANVAS_ENV` is unset. The token must be allowed to delete enrollments. |
| `CANVAS_ACCOUNT_ID` | Root account searched for term-based courses. |

Term data lives in code, in `term_config.py`: the Canvas term IDs (`SUMMER`, `FALL`, `SPRING`), `ORGS_SUB_ACCOUNT_ID` (204), the per-key filter rules, and `LAST_REVIEWED`. **Review that file at the start of each academic year.** Cutoff dates with no offset are read in `CUTOFF_LOCAL_TZ` (America/New_York, set in `service.py`).

## How it works

`orchestration.run_delete_inactive` runs these steps as one background job:

1. **Resolve** the term key to a `TermDefinition`, parse the cutoff if given, and warn if the term config is stale.
2. **Collect courses.**
   - Term-based keys: `GET /api/v1/accounts/{CANVAS_ACCOUNT_ID}/courses?enrollment_term_id=…`, then filter on the client by the term's exclude strings, course-number range, prefix list, GT sub-session, and no-prefix rules.
   - `orgs`: `GET /api/v1/accounts/204/courses`, dropping courses with no SIS ID.
   - Keys with `include_orgs` (fall-main, spring-main, summer-on-ground) add the org courses too.
3. **Scan** each course with `GET /api/v1/courses/{id}/enrollments?state[]=inactive`, limited to `concurrency` requests at a time. One progress event is sent per course.
4. **Filter** with `models.filter_targetable`: the enrollment must be inactive, must have both SIS IDs (rollback-safe), and must pass the cutoff if one is set. Everything else is counted as skipped.
5. **Audit log** line, then stop here for a dry run. Every row is left as *targeted*.
6. **Delete** (real run only): **`DELETE /api/v1/courses/{course_id}/enrollments/{id}?task=delete`** for each target, limited to `concurrency` at a time. Each row is marked *deleted* or *failed* (with the error text).
7. The result (`rows`, `stats`, `metrics`) is stored on the job. The rollback CSV and the xlsx are built from it when someone downloads them.

## Files

| File | Role |
|---|---|
| `__init__.py` | Package marker. |
| `routes.py` | FastAPI router: validation, job submission, SSE, rows, rollback CSV and xlsx writers. |
| `schemas.py` | Pydantic request/response models. |
| `orchestration.py` | `run_delete_inactive`, the job pipeline described above. |
| `service.py` | `DeleteInactiveService` (Canvas fetch/delete calls, course filtering), `parse_cutoff`, `resolve_term`, SIS-ID regex helpers. |
| `models.py` | Targeting rules (`is_target_enrollment`, `can_rollback`, `is_before_cutoff`, `filter_targetable`), `TargetedEnrollment`, `RunSummary`. |
| `term_config.py` | `TermDefinition` and the `TERM_DEFINITIONS` table, reviewed yearly. |
| `exceptions.py` | `UnknownTermKeyError`, `CutoffParseError`. |
| `tests/unit/` | Unit tests for models, service, orchestration, term config. |

Frontend: `frontend/src/tools/delete_inactive/` (`DeleteInactivePage`, `DeleteInactiveForm`, `ProgressView`, `ResultsTable`, `useDeleteInactive` hook, each with a `*.test.js(x)` next to it).

## Testing

```powershell
# backend (unit + route tests)
.\.venv\Scripts\python.exe -m pytest tools/delete_inactive tests/api/test_delete_inactive_routes.py -m "not integration" -q -p no:cacheprovider

# frontend (from frontend/)
npx vitest run src/tools/delete_inactive
```

No test contacts Canvas. Canvas is mocked with `httpx.MockTransport`, and the route tests stub the orchestrator.

## Known limitations / TODO

- **Aborting a real run partway leaves no rollback CSV in the UI.** A cancelled job stores no result, so `/rollback` returns 409 even if some deletions already went through. The targeted list is only in the server log (the PRE-DELETION AUDIT line and the per-deletion error lines). Avoid aborting during the *Deleting* phase.
- The rollback CSV restores the **base** role (`student`, `teacher`, …) from the Canvas enrollment `type`. A custom role, such as a custom TA role, comes back as its base role.
- Skipped enrollments (missing SIS IDs, cutoff misses) are only logged. They are not in any download.
- `term_config.py` is hard-coded per academic year. The reference README listed term keys that never existed in code (see that file's docstring).
- The `-GA` / `-OL-2` exclusions on `fall-main` / `spring-main` are plain substring matches on the SIS ID or name. A **prefixed** SIS ID such as `202650GA-…` or `202650B2-…` does not contain `-GA` or `-OL-2`, so those courses also land in the *main* run, not only in *gaming* / *ol2*. Please confirm with the registrar's SIS-ID conventions.
- If a Canvas `updated_at` timestamp is malformed while a cutoff is set, the job fails during filtering (before anything is deleted).
- Job state is in memory. Restarting the server loses running and finished jobs, including their downloads.
