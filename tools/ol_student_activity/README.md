# Online Student Activity Report

Builds a per-student, per-course report for every **online section** in a Canvas
enrollment term. Each row has the student's current score and a "failing" flag,
plus missing and late assignment counts, page views, participations, and the
student's last page view and last participation dates. CETL staff run it during
a term to find online students who are falling behind or have gone quiet. The
output is an Excel workbook with separate undergrad and grad sheets.

The tool only **reads** from Canvas. It never writes anything back.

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

4. Open <http://localhost:5173/ol_student_activity>.

**First run:** Read-only. One term.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `ol_student_activity` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/ol_student_activity`** ("Online Student Activity").

Form inputs:

| Field | Notes |
|---|---|
| Account ID | Optional. Blank means `CANVAS_ACCOUNT_ID`. |
| Term | Pick one from the dropdown (loaded from the default account), or click "Don't see it? Enter the term name" and type the exact name. The name match ignores case and surrounding spaces. |
| Academic level | Undergrad + grad (default), undergrad only, or grad only. |
| *Advanced:* Online-section marker | The substring of the SIS course id that marks an online section. Default `-OL-`. |
| *Advanced:* Failing threshold | A score above 0 and below this value is flagged failing. Default 60. A score of exactly 0 is never flagged, because it can't be told apart from "nothing graded yet". |
| *Advanced:* Concurrency / Submissions concurrency | Number of parallel Canvas requests (1–50, default 20) and parallel submissions requests (1–20, default 5). |

While the report runs, the sidebar shows progress messages. When it finishes,
you get:

- **Summary card**: term, row count, undergrad and grad counts, failing count,
  and excluded-assignment count. If any Canvas requests failed, a warning shows
  how many, and lists any course that was left out of the report entirely.
- **Results table**: filter by name or course text, by level, or "Failing
  only". It shows 100 rows per page, and failing rows are highlighted.
- **Download Excel**: `ol_student_activity_<jobid>.xlsx`, with these sheets:
  - `UndergradActivity` and `GradActivity`: Name, SIS User ID, Email, SIS
    Course ID, Course Name, Current Score, Missing, Late, Page Views,
    Participations, Last Page View, Last Participation. A failing student's
    score cell is filled red.
  - `FilteredAssignments` (only when there are any): assignments left out of
    the missing/late counts because **every** enrolled student was missing or
    late on them. That usually means an assignment that isn't really due yet.

## API

All paths are under `/api/ol_student_activity`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/terms?account_id=` | List enrollment terms (id, name, start_at, end_at) for the dropdown. |
| POST | `` | Start a run. Body: `ActivityReportRequest` (`term_id` **or** `term_name`, `level`, optional `account_id`, `search_term`, `failing_threshold`, `concurrency`, `submission_concurrency`). Returns `202 {job_id}`; returns 422 on invalid input. |
| GET | `/{job_id}` | Job snapshot. `rows` is replaced by `row_count`, and `exclusions` is dropped. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Finished rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/download` | The xlsx workbook (409 until the job succeeds). |
| DELETE | `/{job_id}` | Cancel a running job (409 if it already finished). |

## Configuration

| Env var | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or `CANVAS_ENV` + `_TEST`/`_BETA`/`_PROD` pairs) | — | Canvas connection (shared settings). |
| `CANVAS_ACCOUNT_ID` | — | Account used when the request has no `account_id`. |
| `OL_ACTIVITY_SEARCH_TERM` | `-OL-` | Online-section marker when the form leaves it blank. |
| `OL_ACTIVITY_FAILING_THRESHOLD` | `60.0` | Failing threshold when the form leaves it blank. A value that isn't a number falls back to 60. |

## How it works

**Read-only. No Canvas writes.**

1. **Resolve the term.** `GET /api/v1/accounts/:id/terms`, matched by id or by
   exact name. An unknown or ambiguous term fails the job with a clear message.
2. For each requested level (undergrad, then grad):
   1. **Courses.** `GET /api/v1/accounts/:id/courses?enrollment_term_id=…`.
      Canvas's `search_term` filter is deliberately *not* used, because its
      pagination has been seen to break on large result sets. Courses are kept
      when their SIS id contains the marker and the course-number segment
      (`<term>-<dept>-<num>-…`) matches the level: 500 and up is grad.
   2. **Enrollments.** `GET /courses/:id/enrollments?role=StudentEnrollment`.
      Enrollments with `enrollment_state=inactive` are dropped. Those are
      students deactivated through an SIS import.
   3. **Assignment groups.** `GET /courses/:id/assignment_groups?include[]=assignments`.
      Only assignments with more than 0 points, in groups weighted above 0%,
      count toward missing and late.
   4. **Analytics summaries.** `GET /courses/:id/analytics/student_summaries`,
      used for page views and participations. A 404 just means no data.
   5. **Submissions.** `GET /courses/:id/students/submissions?student_ids[]=all&grouped=true`.
      This call runs under its own, tighter concurrency limit because it's the
      heaviest endpoint. Any assignment that every enrolled student is missing
      or late on is excluded from the counts and listed on FilteredAssignments.
   6. **Students and activity**, in parallel: `GET /users/:id` and
      `GET /courses/:id/analytics/users/:uid/activity`.
   7. **Merge.** Everything is joined onto the enrollments, giving one row per
      student per course. The merge drops Canvas's "Student, Test", the
      `UNV-800` placeholder course, and any row with no student name or
      course SIS id. Then it sets the failing flag.
3. The job returns `rows`, `exclusions`, `stats`, and `metrics`.

**Failure handling.** An error in term resolution or in the account course
list fails the whole job. An error on one course or one student does not.
This covers a Canvas 4xx/5xx after retries, and a network error after
retries. The failed request is counted, the job emits a `warning` event, and
the totals land in `stats`:

- `failed_request_count`
- `failures_by_stage`
- `courses_failed`: SIS ids of courses whose enrollments couldn't be fetched,
  so they have no rows at all

Other failed stages leave the rows in place with zero counts or blank dates.
The exception is a failed student-profile request: that student's rows are
dropped, because the report has no name to show.

## Files

| File | Role |
|---|---|
| `routes.py` | FastAPI router: terms, start/cancel, snapshot, SSE stream, rows, and the xlsx download (`_write_xlsx_to_buffer`). |
| `schemas.py` | Pydantic request and response models (`ActivityReportRequest`, `ActivityRowResponse`, …). |
| `orchestration.py` | `run_ol_student_activity`: resolves the term, builds each level, emits progress and warnings, assembles stats. |
| `service.py` | The Canvas fetchers (each tolerant of per-item failures), submission-stat math, and `merge_and_clean`. |
| `models.py` | Dataclasses for Canvas entities: `Course` (with level), `Enrollment`, `Student`, `AssignmentGroup`, `SubmissionStats`, `Summary`, `Activity`. |
| `config.py` | `OL_ACTIVITY_*` settings. |
| `exceptions.py` | `TermResolutionError`. |
| `frontend/src/tools/ol_student_activity/` | `ActivityPage`, `ActivityForm`, `ProgressView`, `ResultsTable`, and the `useActivityReport` hook. |

## Testing

```powershell
# backend
.\.venv\Scripts\python.exe -m pytest tools/ol_student_activity tests/api/test_ol_student_activity_routes.py -m "not integration" -q -p no:cacheprovider

# frontend (from frontend/)
npx vitest run src/tools/ol_student_activity
```

## Known limitations / TODO

- The term dropdown always loads terms for the default account. Typing an
  Account ID doesn't reload it, so use "enter the term name" for another account.
- Progress messages are text only, with no percentage. The progress bar is
  decorative until the run completes.
- A student enrolled twice in the same course (for example, two sections
  cross-listed into one course) gets two identical rows.
- Level comes only from the SIS course number. A SIS id that doesn't follow
  `<term>-<dept>-<num>-…` is treated as undergrad.
- Live `warning` events aren't shown while the run is in progress. They
  appear in the summary card once the run finishes.
