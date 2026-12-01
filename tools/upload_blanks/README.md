# Upload Blank Submissions

Submits a blank one-page PDF **on behalf of** every active student who hasn't submitted an
assignment yet, so the assignment can be graded (for example, a zero for a missing paper)
without waiting on students who will never submit.

> **Writes to Canvas.** Each uploaded student gets a real `online_upload` submission
> (a file in their submission folder plus a submission attempt). The dashboard can't undo
> this; a teacher would have to grade or excuse it in SpeedGrader. Always preview first.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (the token's user must be allowed to submit for students, e.g. an account admin), `CANVAS_ACCOUNT_ID`.
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/upload_blanks>.

**First run:** **Submits for real students.** Use a sandbox course, or Canvas beta. To practise against Canvas beta instead of live, set `CANVAS_ENV=beta` with `CANVAS_BASE_URL_BETA` / `CANVAS_TOKEN_BETA` in `.env` and restart the backend; remove `CANVAS_ENV` again afterwards.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `upload_blanks` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **Upload Blank Submissions** (`/upload_blanks`).

1. **Course.** Pick a term (the current one is preselected) and search by SIS ID, course
   code or name, e.g. `HST-106`. A clear match is picked automatically; otherwise pick from
   the list. "HST106" and "HST 106" also find `HST-106`. A Canvas course ID works too.
2. **Assignment.** Search by name; typos are fine. Assignments that can't take a PDF
   (no file uploads, or limited to other file types) are shown but can't be picked.
3. **Students to omit** (optional). Search the course's students by name, SIS ID or login
   and click to omit or un-omit them.
4. **Preview.** Shows who will get a blank, who is omitted and who already submitted.
   Nothing changes in Canvas.
5. **Confirm and upload.** Type `UPLOAD` and click **Upload N blanks**. Progress is live;
   results show per student, with an Excel download.

Always skipped: the Canvas Test Student, students who already have a submission (including
one awaiting review), and omitted students.

**Only previewed students are uploaded for.** The plan is re-read from Canvas when the upload
starts. Anyone who submitted (or left the course) since the preview is skipped and listed as
such. Anyone who became eligible after the preview, e.g. a late enrollment, is *not* uploaded
for, because you never saw them; the summary says how many, and a new preview includes them.

## API

Mounted at `/api/upload_blanks`.

| Method | Path | Does |
|---|---|---|
| GET | `/terms` | Terms, newest first; `current` marks the one in progress |
| GET | `/courses?query=&term_id=` | Course search (`{match, options}`); a query under 3 characters is a 422 |
| GET | `/courses/{id}/assignments?query=` | Assignment search; `uploadable` / `problem` per assignment |
| GET | `/courses/{id}/students?query=` | Active-student search |
| POST | `/preview` | `{course_id, assignment_id, omit_ids}` → who would get a blank; an unuploadable assignment is a 422 |
| POST | `` | `{course_id, assignment_id, omit_ids, student_ids}` → `{job_id}` (**writes to Canvas**) |
| GET | `/{job_id}` | Status and stats (rows collapsed to `row_count`) |
| GET | `/{job_id}/stream` | Server-sent progress events |
| GET | `/{job_id}/rows` | Per-student rows: `uploaded`, `failed` or `skipped`, with a detail |
| GET | `/{job_id}/download` | The rows as `upload_blanks_<id>.xlsx` |
| DELETE | `/{job_id}` | Cancel; blanks already submitted stay submitted |

Canvas failures in the picker and preview endpoints come back as a 502 with Canvas's reason
(404 when Canvas says the course doesn't exist).

## Configuration

No settings of its own. It uses the dashboard's `CANVAS_BASE_URL`, `CANVAS_TOKEN` and
`CANVAS_ACCOUNT_ID` (courses are searched in that account). The token's user must be allowed
to submit on behalf of students, e.g. an account admin.

## How it works

- `search.py`: pure fuzzy ranking (rapidfuzz) for the three pickers, ported from the original
  tool's `canvas_search.py`.
- `service.py`: Canvas reads for the pickers and the plan, and the upload:
  1. `POST .../submissions/{user_id}/files` asks Canvas for an upload slot.
  2. The PDF goes to the returned `upload_url`, usually a separate file host. This request
     carries **no** Canvas token. If the file host redirects back to Canvas to confirm
     (Canvas's older flow), the confirmation is only followed to the Canvas server itself.
  3. `POST .../submissions` creates the `online_upload` submission for that user.
- `orchestration.py`: the background job. It re-plans, uploads concurrently (20 at a time),
  and records each student's outcome; one student's failure doesn't stop the rest.
- The picker lists (a course's assignments and students, a term's courses) are kept in
  memory for two minutes so typing doesn't refetch them on every keystroke. The plan never
  uses that cache: the preview and the upload always read fresh data.

## Files

    tools/upload_blanks/
    ├── routes.py          endpoints above
    ├── schemas.py         request/response models
    ├── service.py         Canvas reads, the plan, the 3-step upload
    ├── search.py          fuzzy ranking for the pickers
    ├── orchestration.py   the upload job
    ├── exceptions.py      SearchError, PlanError, UploadError
    └── tests/             fake_canvas.py + unit tests
    frontend/src/tools/upload_blanks/
    ├── UploadBlanksPage.jsx, SetupForm.jsx, PreviewPanel.jsx, ProgressView.jsx, ResultsTable.jsx
    ├── useUploadBlanks.js (job lifecycle), api.js (fetch helpers)
    └── *.test.jsx / *.test.js

## Testing

    pytest tools/upload_blanks tests/api/test_upload_blanks_routes.py
    cd frontend && npx vitest run src/tools/upload_blanks

The backend tests run against `tests/fake_canvas.py`, an in-memory Canvas behind a real
`CanvasClient`; they check, among other things, that the Canvas token is never sent to the
file host.

## Known limitations / TODO

- Omitting is by Canvas user ID, through the picker. The original command-line tool's
  `--omit` / `--omit-file` lists of SIS IDs, logins or emails aren't carried over; the
  command-line script itself isn't part of the dashboard.
- Courses are searched in `CANVAS_ACCOUNT_ID` only (the original found the root account).
  If that's a sub-account, courses outside it won't be found.
