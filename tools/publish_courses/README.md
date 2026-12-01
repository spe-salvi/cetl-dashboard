# Publish Courses

Bulk publish or unpublish every course in one Canvas enrollment term,
optionally limited to online or on-ground sections. CETL staff run it at
the start of a term (publish everything that has people enrolled) or to
pull back a term's courses (unpublish). A dry-run preview shows exactly
what would happen, and can be downloaded as Excel, without changing any
course.

> **This tool WRITES to Canvas.** A non-dry run changes the published
> state of real courses. Dry run is on by default in the form — always
> preview first.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token must be allowed to edit courses), `CANVAS_ACCOUNT_ID`.
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/publish_courses>.

**First run:** **Publishes or unpublishes courses.** Run the dry-run preview first and check the list. To practise against Canvas beta instead of live, set `CANVAS_ENV=beta` with `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env` and restart the backend; remove `CANVAS_ENV` again afterwards.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `publish_courses` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/publish_courses`** ("Publish Courses").

Form inputs:

| Field | Meaning |
|---|---|
| Account ID | Optional. Canvas account to work in; defaults to `CANVAS_ACCOUNT_ID`. |
| Term | Pick from the term dropdown (loaded from Canvas), or click "Don't see it? Enter the term name" and type an exact name (case-insensitive). |
| Action | Publish or Unpublish. |
| Modality | All sections, Online only, or On-ground only. |
| Dry run | On by default. Preview only; no Canvas writes. |
| Concurrency | 1–50 courses processed at once (default 20). |

When the dry-run box is unchecked the form shows a warning describing what
the real run will do.

Output: a progress bar while courses are processed, then a summary
(matched / success / skipped / failed, or "would apply" for a preview) and
a table with one row per course: course name, SIS ID, previous state,
status, detail, Canvas ID. The table can be searched and filtered by
status. **Download Excel** gives the same rows in a single-sheet workbook
(`publish_courses_run_<id>.xlsx`, sheet "Publish-Unpublish Results"; or
`publish_courses_DRYRUN_<id>.xlsx`, sheet "Dry Run Preview").

Each course gets one status:

- **success** — Canvas accepted the change.
- **skipped** — no call was made: the course was already in the target
  state, or (publish only) it has no students and no teachers.
- **failed** — Canvas rejected the change. The usual cause is unpublishing
  a course that already has student submissions; Canvas won't allow that.
  The Canvas error is shown in the Detail column.
- **dry_run** — preview only: this course would have been changed.

## API

All under `/api/publish_courses`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/terms?account_id=` | List enrollment terms (`id`, `name`, `start_at`, `end_at`) for the dropdown. |
| POST | `` | Start a run. Body: `PublishRequest` (see `schemas.py`). Returns `{job_id}` (202). 422 if neither or both of `term_id`/`term_name` are given, `concurrency` is outside 1–50, or `online_sis_pattern` is not a valid regex. |
| GET | `/{job_id}` | Job snapshot; `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Outcome rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/download` | Outcome rows as xlsx (409 until the job succeeds). |
| DELETE | `/{job_id}` | Request cancellation (409 if already finished). |

`PublishRequest` also takes `online_sis_pattern`, a regex for what counts
as an online course. There is no form field for it, so it can only be set
through the API.

## Configuration

The tool has no settings of its own. It uses the shared settings
(`elearning_shared.config`):

| Env var | Use |
|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Canvas connection (or the `_TEST`/`_BETA`/`_PROD` pair selected by `CANVAS_ENV`). The token must be allowed to edit courses in the account. |
| `CANVAS_ACCOUNT_ID` | Default account when the request has no `account_id`. |

## How it works

1. **Resolve the term** — `GET /api/v1/accounts/:account/terms`. A term id
   must exist; a term name must match exactly one term
   (case-insensitive, whitespace-trimmed). If the name doesn't match, the
   error lists terms whose names contain it. Either failure fails the job.
2. **Fetch courses** — `GET /api/v1/accounts/:account/courses?enrollment_term_id=…&include[]=total_students&include[]=teachers`
   (paginated, 100 per page).
3. **Filter by modality** — a course is *online* if its SIS course id
   matches `online_sis_pattern` (default `-OL-`, case-sensitive, anywhere
   in the id); everything else, including courses with no SIS id, is
   *on-ground*.
4. **Apply the action** to each matching course, up to `concurrency` at a
   time. For each course, in this order:
   1. Already in the target state (`available` for publish, `unpublished`
      for unpublish) → skipped.
   2. Publishing a course with 0 students and 0 teachers → skipped.
   3. Dry run → `dry_run`, no call.
   4. Otherwise **`PUT /api/v1/courses/:id` with `course[event]=offer`
      (publish) or `claim` (unpublish)** → success, or failed if Canvas
      returns an error. One course failing never stops the others.
5. If any course failed, a `warning` event is emitted. The result holds
   `rows`, `stats` (term, action, modality, dry_run, `total_in_term`,
   `matched_filter`, `counts` per status) and `metrics`.

Cancelling stops the work that hasn't started yet. Courses that were
already changed stay changed.

## Files

- `routes.py` — FastAPI router and the xlsx writer (`_write_xlsx_to_buffer`).
- `schemas.py` — request/response models (`PublishRequest`, `TermResponse`, `CourseOutcomeResponse`, `JobCreated`).
- `orchestration.py` — `run_publish_courses`, the job pipeline (resolve → fetch → filter → bounded apply).
- `service.py` — modality classification, enrollment guard, `apply_action_to_course` (the only Canvas write), `PublishCoursesService` (terms, courses).
- `models.py` — `Modality`, `Action`, `OutcomeStatus`, `CourseOutcome`, `RunSummary`.
- `exceptions.py` — `TermResolutionError`.
- `tests/unit/` — service, orchestration and model tests.
- Frontend: `frontend/src/tools/publish_courses/` — `PublishPage`, `PublishForm`, `ProgressView`, `ResultsTable`, `usePublishCourses`.
- Route tests: `tests/api/test_publish_courses_routes.py`.

## Testing

From the repo root:

    .\.venv\Scripts\python.exe -m pytest tools/publish_courses tests/api/test_publish_courses_routes.py -m "not integration" -q -p no:cacheprovider

Frontend, from `frontend/`:

    npx vitest run src/tools/publish_courses

All tests use mocked Canvas (`httpx.MockTransport`); none touch a real
Canvas instance.

## Known limitations / TODO

- Modality is guessed only from the SIS course id pattern. Courses without
  an SIS id always count as on-ground.
- Only `available` counts as published. Concluded (`completed`) or
  `deleted` courses get the publish/unpublish call like any other course,
  and Canvas decides what happens.
- The enrollment guard uses `total_students` and `teachers` from the course
  listing. It only applies to publishing; empty courses are still
  unpublished.
- Nothing can be undone after a real run. To reverse it, run the opposite
  action. Courses with submissions can't be unpublished.
- `online_sis_pattern` has no form field.
- No integration tests against a real Canvas instance.
