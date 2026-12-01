# ReadyGo Feed

Builds the course-feed CSVs that CETL uploads to ReadyGo at the start of a
term. A staff member picks a Canvas enrollment term; the tool lists that
term's online courses (course code containing `-OL-` by default), splits
them by graduate/undergraduate level and by session (first 8 weeks, second
8 weeks, full semester), and offers each group ("segment") as its own CSV
in ReadyGo's upload format. Only courses with at least one **active**
teacher or student are included (a teacher with zero students counts).
Invited, deactivated, concluded and rejected enrollments don't count, so
a course whose only people are in those states is left out. Run it once per term, or again whenever the
online course list changes.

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

4. Open <http://localhost:5173/readygo_feed>.

**First run:** Read-only. Check the CSVs before uploading them to ReadyGo. The form's **Beta** option needs `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env`.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `readygo_feed` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/readygo_feed`** (ReadyGo Feed).

Form inputs:

| Field | Required | Notes |
|---|---|---|
| Term | yes, unless `READYGO_DEFAULT_TERM` is set | Canvas term, picked by name; "Configured default term" uses `READYGO_DEFAULT_TERM`. |
| Semester type | no | `Fall/Spring` (3 segments) or `Summer` (5 segments). Blank uses `READYGO_SEMESTER_TYPE`. |
| Canvas instance | no | `Live` (default) or `Beta`. Beta is greyed out unless beta credentials are configured. |
| Account ID | no | Canvas account to list courses from. Blank uses `CANVAS_ACCOUNT_ID`. |
| Course search term (Advanced) | no | Passed to Canvas's course search. Blank uses `READYGO_SEARCH_TERM` (`-OL-`). |

Output: a summary (courses matched, courses skipped for having no active
teacher or student, semester type, instance) and a table
with one row per segment, showing its course count and a **CSV** download link.

Segments:

| Label | Fall/Spring | Summer | Contents |
|---|---|---|---|
| `grad_ol_one` | yes | yes | Graduate (course number 500+) codes containing `-OL-1` |
| `grad_ol_two` | yes | yes | Graduate codes containing `-OL-2` |
| `undergrad_ol_one` | – | yes | Undergraduate codes containing `-OL-1` |
| `undergrad_ol_two` | – | yes | Undergraduate codes containing `-OL-2` |
| `ol_long` | yes | yes | Every matched course **not** containing `-OL-1`, `-OL-2` or `UNV-800`, both levels |

Each CSV is UTF-8 with a BOM (so Excel opens it cleanly) and has the
columns `sisCourseIds, lmsCourseIds, lmsUserIds, sisUserIds,
customStartDate, customEndDate`. Only `sisCourseIds` is filled in; the
other columns are left blank. File name: `readygo_<label>_<jobid8>.csv`.

## API

All under `/api/readygo_feed`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/config` | Form defaults and whether beta credentials exist |
| POST | `` | Start a run; body `{term_id?, semester_type?, env?, account_id?, search_term?}` → `202 {job_id}` |
| GET | `/{job_id}` | Job snapshot; segments collapsed to `{label, count}` |
| GET | `/{job_id}/stream` | Server-sent progress events (`start`, `progress`, `warning`, `result`/`error`/`cancelled`) |
| GET | `/{job_id}/segments` | `[{label, count}]` for a finished job (409 while running) |
| GET | `/{job_id}/segments/{label}/download` | One segment as CSV (404 unknown label, 409 while running) |
| DELETE | `/{job_id}` | Cancel a running job (409 if already finished) |

## Configuration

| Env var | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | – (shared) | Live Canvas |
| `CANVAS_ACCOUNT_ID` | – (shared) | Account to list courses from when the form leaves it blank |
| `CANVAS_BASE_URL_BETA`, `CANVAS_TOKEN_BETA` | unset | Beta Canvas; only needed for `env=beta` |
| `READYGO_SEARCH_TERM` | `-OL-` | Default course search term |
| `READYGO_SEMESTER_TYPE` | `fa-sp` | Default segment profile (`fa-sp` or `summer`; anything else falls back to `fa-sp`) |
| `READYGO_DEFAULT_TERM` | unset | Term used when the form leaves Term ID blank (ignored if not a number) |

## How it works

**Read-only: this tool never writes to Canvas.** Its only output is the CSV downloads.

1. `POST /api/readygo_feed` validates the body (`schemas.ReadyGoRequest`) and
   submits `orchestration.run_readygo_feed` to the shared `JobRegistry`.
2. The orchestration fills blank fields from config and fails the job if no
   term is available. For `env=beta` it builds a second `CanvasClient` that
   borrows the live client's connection pool and cache.
3. It lists courses with `GET /api/v1/accounts/:account_id/courses?search_term=…&enrollment_term_id=…&with_enrollments=true&per_page=100`
   through the shared `CanvasClient.get_paginated_json`, which pages by
   reissuing these filters with `page=N` rather than following Canvas's
   sometimes-broken `Link: next` URL.
4. For every course, `_count_active_people` lists its active teacher and
   student enrollments
   (`GET /api/v1/courses/:id/enrollments?type[]=TeacherEnrollment&type[]=StudentEnrollment&state[]=active`,
   8 courses at a time) and sets the course's teacher and student counts
   from them. Then `service.split_by_people` drops every course where both
   are 0. The course listing alone can't decide this: `with_enrollments=true`
   counts enrollments in every state (and Student View test students), and
   `include[]=teachers` lists deactivated teachers too. Expect roughly one
   extra Canvas call per course, about 30 seconds for a full term. The skipped count is in
   `stats.skipped_empty` and the skipped codes are logged.
5. `service.build_segments` decides each course's level from the first
   number in the 2nd or 3rd dash-separated part of its course code
   (`THE-501-OL-1A` → 501 → grad) and filters by code substrings into the
   segments above. Courses with no detectable level only appear in `ol_long`.
6. `service.segment_rows` turns each segment into ReadyGo-shaped rows; the
   job result holds `{segments: [{label, count, rows}], stats, metrics}`. A
   `warning` event is emitted if no courses matched.
7. The download route writes one segment with `csv.DictWriter` (so commas,
   quotes and non-ASCII text are escaped/encoded correctly) and encodes it
   `utf-8-sig`.

## Files

- `config.py` — `ReadyGoSettings`: beta credentials and the `READYGO_*` defaults.
- `schemas.py` — request body, `JobCreated`, `SegmentSummary`, `ToolConfig`.
- `service.py` — `Course`/`Segment` models, level detection, code filters, segment profiles, row builder.
- `orchestration.py` — the job body: resolve client, list courses, build segments, emit progress.
- `routes.py` — FastAPI router, including the per-segment CSV writer.
- `frontend/src/tools/readygo_feed/` — `ReadyGoPage`, `ReadyGoForm`, `ProgressView`, `SegmentList`, and the `useReadyGoFeed` hook.

## Testing

    .\.venv\Scripts\python.exe -m pytest tools/readygo_feed tests/api/test_readygo_feed_routes.py -m "not integration" -q -p no:cacheprovider

    cd frontend
    npx vitest run src/tools/readygo_feed

## Known limitations / TODO

- Courses with no SIS ID still produce a row with an empty `sisCourseIds`
  cell; ReadyGo can't match those. Consider skipping or flagging them.
- Canvas's `search_term` matches course names and SIS IDs as well as codes,
  so a course whose *name* contains the search term can land in `ol_long`.
- Code matching is plain substring: `-OL-1` also matches `-OL-10`, `-OL-1X`, etc.
- Results live only in memory with the job; they are gone after a server restart.
- `GET /config` returns a plain dict; `schemas.ToolConfig` describes its shape but isn't wired in as a `response_model`.
