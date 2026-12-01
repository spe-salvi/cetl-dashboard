# GK Student Activity

Lists students in a term's **GK Chesterton dual-enrollment courses** (those with
`-GK` in the SIS course ID) who have **never opened their course** in Canvas.
GK Chesterton high-school students take these courses for dual enrollment, and
they are only offered in the spring. CETL staff run this report during the term
to find students who haven't started.

"Never opened" means the student's enrollment in that course has no
`last_activity_at`, which is Canvas's own record of the last time the student did
anything in the course. A student who logged in to Canvas but never opened the GK
course still shows up. The output is an Excel workbook with one sheet.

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

4. Open <http://localhost:5173/gk_student_activity>.

**First run:** Read-only. One term.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `gk_student_activity` and can call them directly. A 503 error
names a setting missing from `.env`. The tests (see Testing below) need none of this
setup beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/gk_student_activity`** ("GK Student Activity").

Form inputs:

| Field | Notes |
|---|---|
| Term | Pick a spring term from the dropdown (newest first), or click "Don't see it? Enter the term name" and type the exact name. The name match ignores case and surrounding spaces, and isn't limited to spring terms. |
| *Advanced:* GK course marker | The text in the SIS course ID that marks a GK course. Default `-GK`. |
| *Advanced:* Concurrency | Number of parallel Canvas requests (1–50, default 20). |

**Parent emails** card: upload the Slate export of Partnership students and
their parents' emails (`.xlsx` or `.csv`) once. The dashboard keeps it, and
every run adds the parents' emails to the report. Use **Replace file** when
Admissions sends a newer export, or **Remove** to stop using it. The file needs
a `FUS Email` and/or `Email` column for the student, and at least one of
`Mom Email`, `Dad Email`, `Legal Guardian Email` (header case doesn't matter).
It holds family contact data, so it lives in the data folder (see
Configuration), never in the code folder.

While the report runs, the sidebar shows progress messages. When it finishes,
you get:

- **Summary card**: term, number of GK courses, students enrolled in them, and how
  many have no activity. If the term has no GK courses, it says so. If any Canvas
  requests failed, a warning shows how many, and lists any course that was left
  out of the report entirely. With a parent file stored, it also shows how
  many reported students had parent emails and how many weren't in the file.
- **Results table**: one row per student per course, sorted by student, so each
  student's courses sit together. Filter by name, email or course text. It
  shows 100 rows per page.
- **Download Excel**: `gk_student_activity_<jobid>.xlsx`, with one sheet,
  `NoActivity`: Name, SIS User ID, Email, SIS Course ID, Course Name, Mom
  Email, Dad Email, Legal Guardian Email. The parent columns are blank when no
  file is stored or the student isn't in it.

## API

All paths are under `/api/gk_student_activity`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/terms?account_id=` | List the account's spring enrollment terms (id, name, start_at, end_at), newest first. |
| GET | `/parents_file` | The stored parent email file (filename, size_bytes, uploaded_at, student_count), or `null`. |
| POST | `/parents_file` | Upload (or replace) the parent email file, form field `file`. 422 with a reason if it's unusable; the earlier file is kept. |
| DELETE | `/parents_file` | Remove the stored file. `{deleted: true/false}`. |
| POST | `` | Start a run. Body: `GkActivityRequest` (`term_id` **or** `term_name`, optional `account_id`, `search_term`, `concurrency`). Returns `202 {job_id}`; returns 422 on invalid input. |
| GET | `/{job_id}` | Job snapshot. `rows` is replaced by `row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Finished rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/download` | The xlsx workbook (409 until the job succeeds). |
| DELETE | `/{job_id}` | Cancel a running job (409 if it already finished). |

## Configuration

| Env var | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or `CANVAS_ENV` + `_TEST`/`_BETA`/`_PROD` pairs) | — | Canvas connection (shared settings). |
| `CANVAS_ACCOUNT_ID` | — | Account used when the request has no `account_id`. |
| `GK_ACTIVITY_SEARCH_TERM` | `-GK` | GK course marker when the form leaves it blank. |
| `GK_ACTIVITY_DATA_PATH` | `<CETL_DATA_DIR>\data\gk_student_activity\` (or `data\gk_student_activity\` locally) | Where the parent email file is kept. Back it up with the rest of the data folder; never commit it. |

## How it works

**Read-only. No Canvas writes.**

1. **Resolve the term.** `GET /api/v1/accounts/:id/terms`, matched by id or by
   exact name. An unknown or ambiguous term fails the job with a clear message.
   The dropdown's `/terms` endpoint uses the same list, keeping only terms with
   "Spring" (as a whole word, any case) in the name.
2. **Courses.** `GET /api/v1/accounts/:id/courses?enrollment_term_id=…`, then kept
   when the SIS course ID contains the marker. Canvas's `search_term` filter is
   deliberately not used (see `ol_student_activity`'s README for why).
3. **Enrollments.** `GET /courses/:id/enrollments?role=StudentEnrollment`.
   Enrollments with `enrollment_state=inactive` (students deactivated through an
   SIS import) are dropped. Invited students are kept.
4. **No activity.** A student is reported for a course when their enrollment has
   no `last_activity_at`. A student enrolled in the same course twice (e.g.
   cross-listed sections) is one row, and counts as active if either enrollment
   has activity. **Paired courses** are treated the same way: the CHM-115 lab
   is folded into the CHM-110 lecture for the same term (`PAIRED_COURSES` in
   `service.py`), so a student in both is one CHM-110 row, and opening either
   course counts. A CHM-115 with no CHM-110 in the run is reported on its own.
5. **Profiles.** `GET /users/:id` for just the reported students, for name,
   SIS user ID and email. Canvas's "Student, Test" is dropped.
6. **Parent emails** (`parents.py`). The Slate export has no student ID, so
   each report row's Canvas email is matched against the file's `FUS Email`
   first, then its personal `Email`, ignoring case. The file covers every
   Partnership student who ever applied (all schools, all terms), so most of
   it is simply never matched. A student on several rows (one per
   application) gets every distinct email from all of them, separated by
   semicolons. Cells with no `@` (e.g. just a surname) are dropped; typos like
   `.con` are kept as Slate has them. A stored file that can't be read
   gives a `warning` and blank parent columns, not a failed run.
7. The job returns `rows`, `stats` (`course_count`, `student_count`, `row_count`,
   failure counts, `parent_file_loaded`, `parents_matched`,
   `parents_unmatched`) and `metrics`.

**Failure handling.** An error in term resolution or in the account course list
fails the whole job. An error on one course or one student does not. This covers
a Canvas 4xx/5xx after retries, and a network error after retries. The failed
request is counted, the job emits a `warning` event, and the totals land in
`stats`:

- `failed_request_count`
- `failures_by_stage` (`enrollments`, `students`)
- `courses_failed`: SIS ids of courses whose enrollments couldn't be fetched,
  so none of their students are in the report

A student whose profile request fails is left out, because the report has no
name to show.

## Files

| File | Role |
|---|---|
| `routes.py` | FastAPI router: spring terms, start/cancel, snapshot, SSE stream, rows, and the xlsx download (`_write_xlsx_to_buffer`). |
| `schemas.py` | Pydantic request and response models (`GkActivityRequest`, `GkActivityRowResponse`, …). |
| `orchestration.py` | `run_gk_student_activity`: resolves the term, runs the pipeline, emits progress and warnings, assembles stats. Also `spring_terms`. |
| `service.py` | The Canvas fetchers (each tolerant of per-item failures), `find_inactive` and `build_rows`. |
| `parents.py` | The stored parent email file: parsing and validation (`parse`), matching (`ParentLookup.find`), adding the columns to rows (`attach`), and save/load/delete on disk. |
| `models.py` | Dataclasses for Canvas entities: `Course`, `Enrollment` (with `last_activity_at`), `Student`. |
| `config.py` | `GK_ACTIVITY_SEARCH_TERM` setting. |
| `exceptions.py` | `TermResolutionError`. |
| `frontend/src/tools/gk_student_activity/` | `GkActivityPage`, `GkActivityForm`, `ParentFileCard`, `ProgressView`, `ResultsTable`, and the `useGkActivityReport` hook. |

## Testing

```powershell
# backend
.\.venv\Scripts\python.exe -m pytest tools/gk_student_activity tests/api/test_gk_student_activity_routes.py -m "not integration" -q -p no:cacheprovider

# frontend (from frontend/)
npx vitest run src/tools/gk_student_activity
```

## Known limitations / TODO

- Only "never opened the course" is reported. A student who opened the course
  once and then stopped isn't flagged; that would need a cutoff date compared
  against `last_activity_at`.
- Run before the term starts, the report will list nearly everyone, since no
  one has opened the course yet.
- Parent emails are only as current as the last uploaded Slate export, and
  are matched by email: a student whose Canvas email isn't in the file (as
  their FUS or personal email) gets blank parent columns. The datalake has no
  usable parent data (Jenzabar's parent fields are empty for these students;
  its Salesforce copy stopped in May 2025; its Slate tables leave out
  family), so a datalake lookup would need a Slate family export added there.
- The term dropdown always loads terms for the default account (`CANVAS_ACCOUNT_ID`).
- Progress messages are text only, with no percentage. The progress bar is
  decorative until the run completes.
