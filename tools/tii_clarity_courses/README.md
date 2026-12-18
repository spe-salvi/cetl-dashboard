# TII Clarity Courses

Finds every Canvas assignment that uses Turnitin Clarity (Writing Clarity
or Standard Clarity) across a set of enrollment terms, and exports them as
an Excel feed file with the columns Turnitin's Clarity setup expects
(`assignmentIds`, `sisCourseIds`, `assignmentNames`, `clarityType`),
followed by two extra columns, `courseUrl` and `assignmentUrl`, holding each
course's and assignment's Canvas address as plain text. CETL
staff run it when they need an up-to-date list of Clarity assignments —
typically once per term, after courses have been built. It always scans
live Canvas.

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

4. Open <http://localhost:5173/tii_clarity_courses>.

**First run:** Read-only. Give it one term ID instead of the default list for a quick run.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `tii_clarity_courses` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/tii_clarity_courses`** (TII Clarity Courses).

- **Account ID** (optional): the Canvas account whose courses are listed.
  Blank = the server's `CANVAS_ACCOUNT_ID`. Must be a positive whole number.
- **Terms to scan** (optional): terms picked by name from the dropdown.
  None picked = every term in the server's `TII_TERMS` list (the hint shows how
  many). Duplicates are scanned once.
- Click **Scan for Clarity assignments**. The progress card first shows
  "Listing courses…" (one step per term), then "Scanning courses…" with a
  bar and `done / total` count. **Abort** cancels the scan.
- When done, the summary shows terms scanned, courses found and Clarity
  assignments found. If any term or course could not be read from Canvas
  (permissions, server errors, timeouts), a warning lists them — the
  report is missing those courses. The results table can be filtered by
  text and by Clarity type. The course and assignment in each row link to
  them in Canvas and open in a new
  tab; a course with no SIS ID shows as **Open course**. **Download Excel**
  gets the one-sheet workbook ("TII Clarity Assignments"), where those
  links are plain text in the `courseUrl` and `assignmentUrl` columns.

## API

All under `/api/tii_clarity_courses`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/config` | `{ default_terms }` for the form. |
| POST | `` (empty) | Start a scan. Body (all optional): `{ account_id, terms: [int] }`. Returns `202 { job_id }`; 422 on bad input. Unknown fields (such as the removed `env`) are ignored. |
| GET | `/{job_id}` | Job snapshot; `result.rows` is replaced by `result.row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress` (`phase: "terms"` then `"courses"`), `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | The matching rows as JSON. 409 until the job has succeeded. |
| GET | `/{job_id}/download` | xlsx attachment `tii_clarity_courses_<id8>.xlsx`. 409 until the job has succeeded. |
| DELETE | `/{job_id}` | Cancel a running scan (409 if already finished). |

Unknown job ids return 404 on every per-job endpoint.

The final result's `stats` hold `terms`, `terms_scanned`,
`terms_failed` (term ids), `courses_found`, `courses_failed` (SIS IDs, or
Canvas ids for courses without one) and `assignments_found`.

## Configuration

Read by `config.py` and the shared settings.

| Env var | Default | Meaning |
|---|---|---|
| `TII_TERMS` | `123,122,…,107` (17 terms: the reference tool's 14 plus 121-123) | Comma-separated term IDs scanned when the form's term field is blank. Invalid or empty values fall back to the default list. |
| `TII_MAX_WORKERS` | 20 | How many courses are scanned at once. Non-numbers and values below 1 fall back to 20. |
| `CANVAS_ACCOUNT_ID` | shared | Account used when the form's account field is blank. |
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or `CANVAS_ENV` pairs) | shared | The Canvas instance scanned. |

## How it works

> **Read-only:** this tool only makes `GET` requests. It never changes
> anything in Canvas.

Every request goes through the dashboard's shared Canvas client (live Canvas).

1. For each term (duplicates removed):
   `GET /api/v1/accounts/:account_id/courses?enrollment_term_id=<term>&per_page=100`.
   Pagination is done by the shared `CanvasClient.paginate()`, which
   drives its own `page` counter and resends the original filters rather
   than following Canvas's `Link: next` URL (that URL is known to drop the
   term filter on later pages of this endpoint). A term that fails is
   recorded in `terms_failed` with a warning; if **every** term fails
   (usually a bad token or account id) the job fails.
2. For every course, concurrently (bounded by `TII_MAX_WORKERS`):
   `GET /api/v1/courses/:id/assignments?per_page=100`, keeping assignments
   whose `submission_types` include `external_tool` and whose
   `external_tool_tag_attributes.url` is exactly one of
   - `https://lti.int.turnitin.com/launch/athena` → **Writing Clarity**
   - `https://lti.int.turnitin.com/launch/lfw` → **Standard Clarity**

   Any error for one course (403, 5xx, timeout) adds it to
   `courses_failed` with a warning; the other courses continue.
3. Return one row per match (`assignment_id`, `course_id` = the course's
   SIS ID, `assignment_name`, `clarity_type`, and `course_url` /
   `assignment_url` built from the Canvas base URL and the
   Canvas course id) plus stats. A run with no
   matches emits a warning.
4. The download endpoint writes the rows to xlsx with the reference
   tool's camelCase headers, the two URL columns last. xlsxwriter's
   automatic URL-to-hyperlink conversion is turned off so they stay text.

## Files

- `__init__.py` — package marker.
- `routes.py` — FastAPI endpoints and the xlsx writer.
- `orchestration.py` — the scan pipeline: client choice, term listing, concurrent course scans, progress/warnings, stats.
- `service.py` — `fetch_and_filter`: one course's assignments → Clarity rows; the two Clarity launch URLs.
- `config.py` — `TII_TERMS`, `TII_MAX_WORKERS`.
- `schemas.py` — request/response models.
- Frontend: `frontend/src/tools/tii_clarity_courses/` (`TiiClarityPage`, `TiiClarityForm`, `ProgressView`, `ResultsTable`, `useTiiClarityCourses` hook).

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/tii_clarity_courses tests/api/test_tii_clarity_courses_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/tii_clarity_courses
```

## Known limitations / TODO

- The default term list is hardcoded and runs up to Summer 2027 (123).
  Terms Canvas creates after that are skipped when the form's term field
  is left empty until someone adds them to `DEFAULT_TERMS` in `config.py`
  or to `TII_TERMS` (one of the per-term updates listed in the root
  README, "When Canvas adds a new term").
- Matching is by exact launch URL. If Turnitin changes its Clarity
  launch URLs (or adds query strings), assignments will silently stop
  matching; update `service.py`.
- Courses are not filtered by state (published, unpublished, concluded):
  every course Canvas lists for the term is scanned.
- Job state lives in memory; a server restart loses running scans and
  their results.
