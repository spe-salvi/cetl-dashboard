# Teacher Activity Report

Builds one spreadsheet of per-student teacher activity for the online
sections in a Canvas term. For every online course and every teacher in
it, the report lists each student's current score, last interaction with
the teacher, ungraded assignment count, and how many submission comments
that teacher has left the student (with the date and assignment of the
latest one). CETL staff run it during a term to see which online
instructors are engaging with students. Canvas has no API for the
teacher-activity page, so the tool logs in to Canvas as an admin and
scrapes it.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID` and the admin login (`CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD`, plus `CANVAS_ADMIN_TOTP_SECRET` if that account has MFA).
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

5. Open <http://localhost:5173/teacher_activity_report>.

**First run:** Read-only. One term; progress should show the automatic login and then each course.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `teacher_activity_report` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/teacher_activity_report`**.

Form inputs:

| Field | Required | Notes |
|---|---|---|
| Term | yes | Canvas term, picked by name (e.g. "Spring 2027"). |
| Account ID | no | Defaults to `CANVAS_ACCOUNT_ID`. |
| Online-section marker (advanced) | no | Course search text; defaults to `TAR_SEARCH_TERM` / `-OL-`. |
| Concurrency (advanced) | no | 1–50 threads for API calls and scraping; default 20. |
| Submissions concurrency (advanced) | no | 1–20 threads for the heavy submissions endpoint; default 5. |

If the automatic login isn't configured, the form shows a warning before
you run. While a run is going you see each phase message and can press
**Abort**. When it finishes, the sidebar shows row / course / teacher
counts (plus a "skipped" count and the warning messages if any course or
teacher was skipped), and the main area shows a filterable, paged table
with a **Download Excel** link.

Report columns (sheet "Teacher Activity"): SIS Course ID, Course Name,
Teacher Name, Student Name, Current Score, Last Student Interaction,
Ungraded Assignments, Professor Comment Count, Last Professor Comment
(UTC), Last Commented Assignment.

Rows are dropped for Canvas's "Test Student" and for any course whose SIS
id contains `UNV-800` (a placeholder course).

## API

All under `/api/teacher_activity_report`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/config` | `{auto_login_available}` — whether the backdoor login env vars are set. |
| POST | `` | Start a run (body: `term_id`, optional `account_id`, `env`, `search_term`, `max_workers`, `comment_workers`). 202 with `{job_id}`; 422 on bad input. |
| GET | `/{job_id}` | Job snapshot; `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Report rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/download` | Report as `.xlsx` (409 until the job succeeds). |
| DELETE | `/{job_id}` | Cancel a running job (409 if already finished). |

## Configuration

| Variable | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | — (required) | Live Canvas host and API token (shared settings). |
| `CANVAS_ACCOUNT_ID` | shared default | Account whose courses are searched, unless the form sets one. |
| `CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD` | — (required) | Automatic browser login used for scraping. |
| `CANVAS_ADMIN_TOTP_SECRET` | — | Solves the MFA code during the automatic login. |
| `TAR_SEARCH_TERM` | `-OL-` | Course search text marking online sections. |
| `TAR_MAX_WORKERS` | `20` | Thread pool size for API calls and scraping. |
| `TAR_COMMENT_WORKERS` | `5` | Thread pool size for the submissions+comments endpoint. |
| `CANVAS_BASE_URL_BETA`, `CANVAS_TOKEN_BETA` | — | Read by the config, but runs with `env: "beta"` are currently rejected (the login only works on live). |

## How it works

**Read-only: this tool never writes to Canvas.** It does log in to the
Canvas web UI as the admin account configured in `.env`.

1. `routes.start_run` validates the request and submits
   `orchestration.run_teacher_activity_report` to the job registry.
2. The orchestrator rejects `env != "live"` and missing login settings,
   then logs in with Playwright (`elearning_shared.web_login`,
   including MFA) to get a `canvas_session` cookie, CSRF token and the
   browser's User-Agent.
3. The blocking pipeline in `service.run_report` runs on a worker thread
   (`asyncio.to_thread`); its progress and warning messages are passed
   back to the job's event stream with `call_soon_threadsafe`.
4. **Find courses:** `GET /api/v1/accounts/:account/courses?search_term=…&enrollment_term_id=…`.
5. **Find teachers** (parallel): `GET /api/v1/courses/:id/users?enrollment_role=TeacherEnrollment`.
6. **Comment data**, once per course (separate, smaller pool):
   `GET /api/v1/courses/:id/students/submissions?student_ids[]=all&include[]=submission_comments&include[]=assignment`
   and `GET /api/v1/courses/:id/enrollments?type[]=StudentEnrollment`
   (to map scraped student names to user ids).
7. **Per (course, teacher) pair** (parallel): `GET /api/v1/users/:teacher`,
   `GET /api/v1/courses/:id`, then scrape the HTML table at
   `/users/:teacher/teacher_activity/course/:id` with the session cookie.
   That teacher's comments on each student's submissions are counted and
   the latest one is recorded.
8. All pairs are combined, filtered, renamed and returned as rows; the
   xlsx is built on download.

Failure handling:

- A course whose roster can't be loaded, or a pair whose page or lookups
  fail, is skipped. The run goes on, the item is reported as a `warning`
  event, and it is counted in `stats.warning_count`.
- A course whose submissions can't be loaded still appears, but its
  comment columns show 0 (also reported as a warning).
- If Canvas serves its login page instead of the activity table, the
  session was refused. The whole run stops with an error, since every
  other page would fail the same way.
- The API client retries 5xx and network errors up to 6 times with
  exponential back-off and honors `Retry-After` on 429. Other 4xx errors
  (401/403/404) fail immediately.
- Cancelling the job tells the worker thread to stop at the next phase
  and skips any scrapes that haven't started yet.

## Files

- `routes.py` — FastAPI router: start, cancel, status, SSE stream, rows, xlsx download, `/config`.
- `schemas.py` — request body (`TeacherActivityRequest`) and `JobCreated`.
- `orchestration.py` — job entry point: validation, automatic login, thread bridge, stats.
- `service.py` — the sync pipeline: teacher pairs, comment stats, scraping, formatting.
- `canvas_client.py` — small sync `requests` client for Canvas REST (retry and pagination).
- `config.py` — `TAR_*` settings and the beta credentials.
- `exceptions.py` — `TeacherActivityCanvasError`, `ScrapingError`.
- `tests/unit/` — tests for the client, config, orchestration and service.
- Route tests: `tests/api/test_teacher_activity_report_routes.py`.
- Frontend: `frontend/src/tools/teacher_activity_report/` (page, form, progress view, results table, `useTeacherActivityReport` hook, and their tests).

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/teacher_activity_report tests/api/test_teacher_activity_report_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/teacher_activity_report
```

## Known limitations / TODO

- Scraping depends on the HTML of Canvas's teacher-activity page. If
  Canvas changes that page, the report breaks.
- Comment counts are matched by student **name**: the scraped name has to
  equal the student's sortable or display name. If it doesn't, that
  student's comment columns show 0. This only goes to the debug log.
- Only the live instance is supported (`env: "beta"` passes validation but
  the run fails); the beta settings and `_resolve_base_url` beta branch are unused.
- `course_count` in the summary counts distinct SIS course ids, so courses
  without an SIS id aren't counted (their rows are still in the report).
- Teacher and course lookups aren't cached: the same teacher is fetched
  once per course they teach.
- Cancelling can't interrupt a request that's already in progress. The
  worker thread finishes its current calls before it stops.
- The automatic login lives in `shared/elearning_shared/web_login.py`
  (shared with gradebook_export).
