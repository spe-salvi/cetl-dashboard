# Gradebook Export

Downloads the gradebook CSV for every published course in a Canvas term and
packs them into a single password-protected (AES-256) ZIP archive. CETL staff
run it at the end of a term, or whenever a records request needs a full
snapshot of grades, instead of opening every course's gradebook and clicking
"Export" by hand. A term with hundreds of courses finishes in one run. Each
course's success or failure is reported in a table.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID` and the admin login (`CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD`, plus `CANVAS_ADMIN_TOTP_SECRET` if that account has MFA). The archive password is typed on the form.
3. Also needed:
   - Chromium for the automatic Canvas login, installed once with `.\.venv\Scripts\python.exe -m playwright install chromium`.
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/gradebook_export>.

**First run:** Read-only. Run one small term; progress should show the automatic login and then each course.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `gradebook_export` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Open the dashboard at **`/gradebook_export`** ("Gradebook Export").

Form inputs:

| Field | Required | Notes |
| --- | --- | --- |
| Term | no | Canvas term, picked by name (e.g. "Spring 2027"). If left on "All terms", the server uses `ENROLLMENT_TERM_ID` from `.env`. If that is also unset, it exports **every term**. |
| Archive Password / Confirm Password | yes | Encrypts the ZIP. It is not saved anywhere, so keep a copy. |
| Stop on first course failure | no | Off by default: failed courses are reported and the rest continue. |

If automatic Canvas login isn't configured (see below), the form shows a
warning before you start.

While it runs, the left panel shows the current step ("Logging in to
Canvas…", then one line per course such as `BUS-601: exported (12/240)`) plus
any warnings. When it finishes:

- the summary shows total / succeeded / failed counts;
- **Download encrypted archive** gives `gradebooks.zip`, which contains
  `gradebooks/<Course Name>_<course id>_gradebook.csv` for each course that
  exported. Open it with 7-Zip, WinZip or another AES-capable unzip tool and
  the password you entered;
- the results table lists every course as **Exported** or **Failed**, with
  Canvas's error text for failures.

You can download the archive **once**. The server deletes it after sending
it. **Abort** cancels a running job. An archive you never download stays on
the server (see limitations).

## API

All routes are under `/api/gradebook_export`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/config` | `{"auto_login_available": bool}`: whether the backdoor login variables are set |
| POST | `` (empty) | Start a run. Body: `{"term_id"?: int, "stop_on_error"?: bool, "archive_password": str}`. Returns `202 {"job_id"}`. A missing or empty password is a 422 |
| GET | `/{job_id}` | Job snapshot (status, result counts, per-course rows, error). The internal `job_dir` is removed |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled` |
| GET | `/{job_id}/courses` | Per-course rows `{course_id, course_code, course_name, succeeded, error}`. 409 until the job succeeds |
| GET | `/{job_id}/download` | The encrypted ZIP (`application/zip`, attachment). 409 if not finished or no course succeeded; 410 if already downloaded or cleaned up. Deletes the job's temp dir after sending |
| DELETE | `/{job_id}` | Cancels a running job and deletes its temp dir. On a finished job it only cleans up (200). 404 if the job is unknown |

The archive password travels only as a separate argument to the pipeline. It
never appears in the job's request data, events, snapshot or logs.

## Configuration

Shared settings (from `elearning_shared.config`):

| Variable | Use |
| --- | --- |
| `CANVAS_BASE_URL` / `CANVAS_TOKEN` (or the `CANVAS_ENV` `_TEST`/`_BETA`/`_PROD` pairs) | Canvas host and API token for the `/api/v1` calls |
| `CANVAS_ACCOUNT_ID` | Account whose courses are listed |
| `CETL_DATA_DIR` | If set, the per-job temp folders go in `<root>/tmp`; otherwise the system temp folder |

Automatic login (shared with the accommodations audit; see `shared/elearning_shared/web_login.py`):

| Variable | Use |
| --- | --- |
| `CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD` | **Required.** Without all three, a run fails immediately |
| `CANVAS_ADMIN_TOTP_SECRET` | Solves the MFA prompt automatically. Needed when the admin account has MFA |

Tool settings (`config.py`):

| Variable | Default | Use |
| --- | --- | --- |
| `ENROLLMENT_TERM_ID` | unset (all terms) | Term used when the form leaves it blank |
| `STOP_ON_ERROR` | off | `1`/`true`/`yes` makes "stop on first failure" the default |
| `OUTPUT_ZIP` | `gradebooks.zip` | Archive filename |
| `MAX_CONCURRENT_EXPORTS` | `20` | Courses exported in parallel (thread pool size) |
| `POLL_INITIAL_WAIT` | `3` | Seconds before the first progress check on a course |
| `POLL_INTERVAL` | `4` | Seconds between progress checks |
| `POLL_MAX_WAIT` | `300` | Seconds before giving up on one course's export |

Invalid or blank numbers fall back to the default.

## How it works

> **Writes to Canvas:** this tool does not change any course, grade or
> setting. However, each "start export" request makes Canvas generate a
> gradebook CSV file and store it in the **logged-in admin user's own files**
> (that is how Canvas's own Export button works). Expect one such file per
> course per run, plus one extra for the first course (see limitations).

1. **Log in** (`orchestration._resolve_client` → `web_login.acquire_web_session`).
   Canvas's gradebook export endpoint is not part of the REST API and only
   accepts a browser session, so a headless Chromium (Playwright) logs in
   through the backdoor login, solves MFA from the TOTP secret, and reads the
   `canvas_session` and `_csrf_token` cookies plus the browser's User-Agent.
   The session is checked with `GET /api/v1/users/self` before going further.
   A bad login fails the run once, with the reason.
2. **List courses**: `GET /api/v1/accounts/:account_id/courses?with_enrollments=true&state[]=available[&enrollment_term_id=…]`
   (Bearer token). Deleted courses are dropped. Numbered pages are requested
   with the original filters each time, because Canvas's `next` links on this
   endpoint can drop them.
3. **Canary check**: the real "start export" request is tried on up to three
   courses. If every one is refused with 401/403/422 (expired session, MFA,
   bad CSRF), the run stops with Canvas's message instead of failing every
   course the same way.
4. **Export each course** in a thread pool (`MAX_CONCURRENT_EXPORTS` at a time):
   1. `POST /courses/:id/gradebook_csv` (cookie session + `X-CSRF-Token`) returns an attachment id and a progress id;
   2. poll `GET /api/v1/progress/:id` until `completed` or `failed` (or `POLL_MAX_WAIT`);
   3. `GET /files/:attachment_id/download?download_frd=1` (cookie session) for the CSV bytes.

   Each finished course sends one progress line to the page. Failures are
   recorded per course. With "stop on first failure" the run fails at the
   first one and no archive is written.
5. **Archive**: the successful CSVs are written into an AES-256 ZIP
   (`pyzipper`) in a fresh per-job temp folder. If `pyzipper` is missing, the
   ZIP is written **unencrypted** and a warning is logged.
6. **Cleanup**: the temp folder is deleted after the download, on `DELETE`,
   or straight away if no course succeeded or writing the archive failed.

The pipeline is synchronous (`requests` + threads). `run_gradebook_export`
runs it with `asyncio.to_thread` and passes progress back to the event loop
with `call_soon_threadsafe`.

A 403 is retried with backoff only if its body says "Rate Limit Exceeded".
If an API-token call is refused for MFA, it is retried once using the
logged-in browser session.

## Files

- `routes.py`: FastAPI router (start, status, SSE stream, courses, download, cancel/cleanup).
- `schemas.py`: request/response models (`StartRunIn`, `JobCreated`, `CourseResultOut`).
- `orchestration.py`: the job function: login, canary, off-loop pipeline, archive and temp-dir lifecycle.
- `service.py`: `CourseService` (list courses), `GradebookJobService` (trigger/poll/download one course), `GradebookService` (thread-pool fan-out), `write_archive`.
- `canvas_client.py`: sync Canvas client for both Bearer-token API calls and cookie/CSRF web calls; pagination, rate-limit and MFA handling.
- `shared/elearning_shared/web_login.py` (shared, not in this folder): Playwright backdoor login that produces the web session (reuses `tools/accommodations_audit/session.py`).
- `models.py`: dataclasses for courses, the export envelope, Canvas Progress, and a finished export.
- `config.py`: tool-specific env settings.
- `exceptions.py`: `GradebookCanvasError` (non-2xx from Canvas, with status code).
- `metadata.py`: tool metadata (description, sensitive data, required permissions).
- Frontend: `frontend/src/tools/gradebook_export/` (`GradebookExportPage`, `GradebookExportForm`, `ProgressView`, `ResultsTable`, `useGradebookExport`).

## Testing

From the repo root:

    .\.venv\Scripts\python.exe -m pytest tools/gradebook_export tests/api/test_gradebook_export_routes.py -m "not integration" -q -p no:cacheprovider

Frontend, from `frontend/`:

    npx vitest run src/tools/gradebook_export

No test touches Canvas or launches a browser. Canvas is faked with `MagicMock`
responses, and the login is stubbed.

## Known limitations / TODO

- **Abort doesn't stop in-flight exports.** Cancelling the job stops waiting,
  but the worker threads (inside `asyncio.to_thread`) keep exporting the
  remaining courses against Canvas until they finish. Stopping them would
  need a cancel flag passed into `GradebookService`.
- **The first course is exported twice.** The canary check sends a real
  "start export" request and then discards the result, so the first course
  gets one extra CSV in the admin's Canvas files.
- **"Leave blank to export every term"** in the form is only true when
  `ENROLLMENT_TERM_ID` is unset. Otherwise a blank field means that term.
- **Stop on first failure** fails the whole job and discards the courses that
  had already exported (no partial archive).
- An archive that is never downloaded and never cancelled stays on disk. With
  `CETL_DATA_DIR` set, it is removed at the next server start
  (`paths.clear_temp_dir`). Without it, the folder sits in the system temp
  directory and nothing removes it.
- Only `available` (published) courses are exported. Unpublished and
  concluded courses are not included.
- The archive path (`archive_path`) is still visible in the job snapshot and
  result event. Only `job_dir` is hidden.
