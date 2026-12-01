# Respondus Settings Audit

Checks whether each course in one or more Canvas terms is set up correctly for
Respondus LockDown Browser. For every course it checks three things: that the
LockDown Browser tab is visible to students, that practice ("Test out") quizzes
exist for whichever quiz engines (Classic / New Quizzes) the course's real
Respondus exams use, and that the six standard student-facing Respondus items
exist, sit in a published module, and are published themselves. CETL staff run
it at the start of a term (or before exams) to find courses that need fixing.
It only reads from Canvas.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID`.
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/respondus_settings>.

**First run:** Read-only. One term.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `respondus_settings` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/respondus_settings`** ("Respondus Settings Audit").

Form inputs:

| Field       | Meaning                                                                  |
|-------------|--------------------------------------------------------------------------|
| Terms       | Required. One or more terms, picked by name from the dropdown. |
| Concurrency | How many courses are audited at once (1–50, default 20).                 |

While it runs, the sidebar shows a progress bar (updated about every 5% of
courses). When it finishes you get:

- **Stat pills**: total courses, courses with rule errors, and (only if any)
  courses whose audit failed because of a Canvas/API error.
- **Course Summary table** (one row per successfully audited course): Any
  Present, Course, SIS ID, Tab, Page, File, Link, Classic Quiz, New Quiz. You
  can filter by text, or show only courses with *nothing present* or with the
  *tab not enabled*. 100 rows per page.
- **Download Excel**: `respondus_settings_<job>.xlsx` with three sheets:
  - **Errors**: SIS Course ID, Course Name, Error(s) (messages joined with `; `).
    Courses whose audit failed appear here as `Audit failed: <reason>`.
  - **Items**: one row per standard item per course: Item Name, In Modules,
    Module Published, Item Published, Item Exists, Item Type. Missing items
    appear with Item Exists = FALSE.
  - **Course Summary**: the same data as the on-screen table.

The six standard items:

| Item                                                                        | Recognised as                                   |
|-----------------------------------------------------------------------------|-------------------------------------------------|
| Respondus Lockdown Browser Download                                         | Page title or module link containing "Download" |
| Lockdown Browser Intro Video for Students                                   | Page title or module link containing "Video"    |
| Respondus Lockdown Browser Quick Start Guide Classic Quizzes                | File name containing "Guide Classic"            |
| RLDB-QuickStartGuide-CanvasNewQuizzes-Student                               | File name containing "Guide-"                   |
| Test out Respondus New Quizzes - Requires Respondus LockDown Browser + Webcam     | New Quiz titled with "Test out"           |
| Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam | Classic quiz titled with "Test out"       |

A quiz whose title contains "Respondus" but not "Test out" is treated as a real
Respondus exam. It isn't reported as an item, but it drives the practice-quiz
rules (e.g. "Classic Practice Quiz is Missing!").

## API

All under `/api/respondus_settings`.

| Method | Path                 | Purpose                                                                 |
|--------|----------------------|-------------------------------------------------------------------------|
| POST   | ``                   | Start an audit. Body `{ "term_ids": [int, ...], "concurrency": 20 }`. Returns `202 { job_id }`; 422 if `term_ids` is empty/missing or concurrency is outside 1–50. |
| GET    | `/{job_id}`          | Job status snapshot. The three sheets are collapsed to `errors_count` / `items_count` / `summary_count`; `stats` is kept. |
| GET    | `/{job_id}/stream`   | Server-Sent Events: `start`, `progress`, `warning` (one per failed course), then `result`, `error` or `cancelled`. |
| GET    | `/{job_id}/rows`     | Course Summary rows as JSON (409 until the job has succeeded).         |
| GET    | `/{job_id}/download` | The three-sheet xlsx (409 until the job has succeeded).                |
| DELETE | `/{job_id}`          | Cancel a running audit (409 if it already finished).                   |

Unknown job ids return 404 on every endpoint.

## Configuration

The tool has no settings of its own. It uses the shared settings from
`elearning_shared.config`:

| Variable            | Use                                                        |
|---------------------|------------------------------------------------------------|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Canvas instance and API token (or the `_TEST`/`_BETA`/`_PROD` pair chosen by `CANVAS_ENV`). |
| `CANVAS_ACCOUNT_ID` | Root account whose courses are listed per term.            |

## How it works

**Read-only: this tool never writes to Canvas.**

1. `routes.start_audit` validates the body and submits
   `orchestration.run_respondus_audit` to the shared `JobRegistry`.
2. `RespondusSettingsService.list_courses` lists each term's courses with
   `GET /api/v1/accounts/:account_id/courses?enrollment_term_id=…&per_page=100`.
   Pagination goes through the shared `CanvasClient`, which reissues the
   original parameters for each page instead of trusting Canvas's Link header.
   A failure here fails the whole job (there is nothing to audit without the
   course list).
3. Each course is audited concurrently (bounded by `concurrency`) with 7 calls,
   all `per_page=100`:
   - `GET /api/v1/courses/:id/tabs`: is a tab labelled "LockDown Browser" present?
   - `GET /api/v1/courses/:id/quizzes` and `GET /api/quiz/v1/courses/:id/quizzes`:
     Classic and New Quizzes, used both for the exam/practice rules and to
     find the practice-quiz items.
   - `GET /api/v1/courses/:id/pages?search_term=Lockdown`: download/video pages.
   - `GET /api/v1/courses/:id/files?search_term=Quick Start` and `…=QuickStart`:
     the quick-start guides.
   - `GET /api/v1/courses/:id/modules?include[]=items`: external-URL links,
     plus which module (and whether it is published) each found item lives in.
4. Errors are collected per item (not per course), deduplicated and sorted.
   This fixes the reference tool's bug where only the last item processed
   decided the course's publication verdict.
5. If one course fails (403, 5xx after retries, network timeout, an unexpected
   payload), it becomes an `Audit failed: …` row in Errors, a `warning` event,
   and a count in `stats.api_errors`. The rest of the run continues.
6. Results are sorted by course name and returned as
   `{ errors, items, summary, stats, metrics }`. Cancelling the job also
   cancels the course audits still in flight.

## Files

| File               | Role                                                                 |
|--------------------|----------------------------------------------------------------------|
| `routes.py`        | FastAPI router: start/cancel/status/stream/rows/download, plus the xlsx writer. |
| `schemas.py`       | Pydantic request body and row response models.                     |
| `orchestration.py` | The job function: lists courses, fans out audits, builds the three sheets and stats. |
| `service.py`       | `RespondusSettingsService` (course listing and per-course audit) and the error rules. |
| `models.py`        | `RespondusItem`, the six standard item names, and the matching rules for each Canvas object type. |
| `tests/unit/`      | Unit tests for models, service and orchestration (Canvas faked with `httpx.MockTransport`). |
| `frontend/src/tools/respondus_settings/` | Page, form, progress card, results table and the `useRespondusAudit` hook. |

## Testing

```
.\.venv\Scripts\python.exe -m pytest tools/respondus_settings tests/api/test_respondus_settings_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/respondus_settings
```

## Known limitations / TODO

- Matching is by keyword in titles/filenames, ported verbatim from the
  reference tool. Renamed items won't be recognised, and an unrelated page
  whose title mentions "Lockdown" and "Video" will be.
- Module membership compares an item's id to both a module item's
  `content_id` and its own `id`, as the reference did. Ids from different
  Canvas object types can in principle collide and give a false "in module".
- The error message wording ("A Page is not Published!") is generic for every
  item type, kept for continuity with historical reports. The Errors sheet
  doesn't say *which* item a publication message refers to (use the Items sheet).
- Canvas omits `items` for very large modules in `include[]=items`; links or
  items inside such a module won't be seen.
- If the New Quizzes API isn't available for a course, that course is
  reported as `Audit failed` rather than "no New Quizzes".
- A bad term ID that makes the course listing fail stops the whole job; it is
  not skipped with a warning.
- Courses are not filtered by workflow state, so unpublished and concluded
  courses in the term are audited too.
