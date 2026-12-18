# ReadyGo Feed

Builds the course-feed CSVs that CETL uploads to ReadyGo at the start of a
term. A staff member picks a Canvas enrollment term; the tool lists that
term's online courses (course code containing `-OL-` by default), splits
them by graduate/undergraduate level and by session (first 8 weeks, second
8 weeks, full semester), and offers each group ("segment") as its own CSV
in ReadyGo's upload format. Only courses with at least one **active**
teacher or student are included (a teacher with zero students counts).
Invited, deactivated, concluded and rejected enrollments don't count, so
a course whose only people are in those states is left out. Run it weekly, or whenever someone
requests it.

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

**First run:** Read-only. Check the CSVs before uploading them to ReadyGo.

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
| Account ID | no | Canvas account to list courses from. Blank uses `CANVAS_ACCOUNT_ID`. |
| Course search term (Advanced) | no | Passed to Canvas's course search. Blank uses `READYGO_SEARCH_TERM` (`-OL-`). |

There is no semester-type choice: the tool reads the term's name from
Canvas, and a term whose name contains "Summer" (any case) gets the five
Summer segments; every other term gets the three Fall/Spring segments.

Output: a summary (courses matched, courses skipped for having no active
teacher or student, semester type) and a table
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
other columns are left blank. File name: `readygo_<term>_<label>_<run date>.csv`, e.g.
`readygo_summer-2027_grad_ol_one_2026-12-09.csv` (the term name lower-cased
with hyphens; `term-<id>` if Canvas gave no name).

### Changes since the previous run

Every finished run is saved. When you run a term that has been run
before, each segment also gets a **changes file**: the courses that
entered or left that segment since the previous run of the same term.
The results table shows the counts (`+3 / −1`) and a **↓ Changes** link
for each segment, and says which earlier run it compared with.

- Only runs of the same term are compared: Fall 2026 with Fall 2026,
  never with Summer 2026 or Fall 2025. The account and course search term
  must match too, since a different search term matches different courses.
- Each run is compared with the most recent earlier run of its term, and
  then becomes the run the next one is compared with. A failed or
  cancelled run is not saved.
- On a term's first run there is nothing to compare with, so there are
  no changes files.

The changes file is UTF-8 with a BOM and has the columns
`change, sisCourseIds, courseCode, canvasCourseId`, where `change` is
`added` or `removed`. Added courses come first, each group in course-code
order. Courses are matched on both their Canvas id and SIS id, so a course
whose SIS id changed shows as the old id removed and the new one added.
A segment with no changes downloads with just the header. File name:
`readygo_<term>_<label>_changes_<run date>.csv`.

## API

All under `/api/readygo_feed`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/config` | Form defaults (term, search term) |
| POST | `` | Start a run; body `{term_id?, account_id?, search_term?}` → `202 {job_id}` |
| GET | `/{job_id}` | Job snapshot; segments collapsed to `{label, count}` |
| GET | `/{job_id}/stream` | Server-sent progress events (`start`, `progress`, `warning`, `result`/`error`/`cancelled`) |
| GET | `/{job_id}/segments` | `[{label, count, added, removed}]` for a finished job (409 while running); `added`/`removed` are null on a term's first run |
| GET | `/{job_id}/segments/{label}/download` | One segment as CSV (404 unknown label, 409 while running) |
| GET | `/{job_id}/segments/{label}/changes` | That segment's changes since the previous run of the term, as CSV (404 if there was no earlier run) |
| DELETE | `/{job_id}` | Cancel a running job (409 if already finished) |

## Configuration

| Env var | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | – (shared) | Live Canvas |
| `CANVAS_ACCOUNT_ID` | – (shared) | Account to list courses from when the form leaves it blank |
| `READYGO_SEARCH_TERM` | `-OL-` | Default course search term |
| `READYGO_DATA_PATH` | `<CETL_DATA_DIR>/data/readygo_feed` | Where saved runs are kept (`runs/<account>-<term>-<search term>.json`, the latest run of each term). Back this up with the rest of the data folder. |
| `READYGO_DEFAULT_TERM` | unset | Term used when the form leaves Term ID blank (ignored if not a number) |

## How it works

**Read-only: this tool never writes to Canvas.** Its only outputs are the
CSV downloads and the saved run history on the dashboard's own disk.

1. `POST /api/readygo_feed` validates the body (`schemas.ReadyGoRequest`) and
   submits `orchestration.run_readygo_feed` to the shared `JobRegistry`.
2. The orchestration fills blank fields from config and fails the job if no
   term is available. Runs always use the shared (live) `CanvasClient`.
   It reads the term (`GET /api/v1/accounts/:account_id/terms/:term_id`);
   `service.semester_type_for_term` picks summer if the name contains
   "summer", fall/spring otherwise.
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
7. `history.load_previous` reads the last saved run of the same account,
   term and search term. If there is one, `service.segment_changes` adds
   `changes: {rows, added, removed}` to each segment and
   `stats.compared_with` records which run it was. Then `history.save_run`
   saves this run in its place (a failed save is logged; the run still
   succeeds, and the next run just has nothing to compare with).
8. The download routes write one segment with `csv.DictWriter` (so commas,
   quotes and non-ASCII text are escaped/encoded correctly) and encodes it
   `utf-8-sig`.

## Files

- `config.py` — `ReadyGoSettings`: the `READYGO_*` defaults.
- `schemas.py` — request body, `JobCreated`, `SegmentSummary`, `ToolConfig`.
- `service.py` — `Course`/`Segment` models, level detection, code filters, segment profiles, row builder, `segment_changes`.
- `history.py` — saves the latest run of each term to disk and loads it for the next run's comparison.
- `orchestration.py` — the job body: resolve client, list courses, build segments, emit progress.
- `routes.py` — FastAPI router, including the per-segment and changes CSV writers.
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
- Results live only in memory with the job; they are gone after a server
  restart. (The saved run history survives, so the next run still gets its
  changes files, but the earlier run's own CSVs can't be downloaded again.)
- Only the latest run of each term is kept, so changes are always relative
  to the run just before; there is no way to compare with an older run.
- `GET /config` returns a plain dict; `schemas.ToolConfig` describes its shape but isn't wired in as a `response_model`.
