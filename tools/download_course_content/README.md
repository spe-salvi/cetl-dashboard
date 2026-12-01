# Course Content Downloader

Backs up every course in one Canvas term. For each course it asks Canvas
for a Common Cartridge (`.imscc`) export, downloads the file, and then
packs all of them into a single AES-256 encrypted ZIP that CETL staff
download from the dashboard. Run it at the end of a term (or before
course shells are deleted or reset) to keep an offline copy of course
content.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID`, and `ZIP_PASSWORD` (the archive password; the job fails without it).
3. Also needed:
   - Disk space: a whole term's exports can be several GB. Set `CETL_DATA_DIR` so the temp files go outside OneDrive.
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/download_course_content>.

**First run:** Read-only, but slow and large. Try a small term first.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `download_course_content` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/download_course_content`** (Course Content Downloader).

- **Term** (optional): the Canvas term to back up, picked by name. Leave it
  on "Default term" to use the server's `CANVAS_TERM_ID`.
- Click **Export Courses**. A progress bar counts finished courses and
  shows each course's current stage ("waiting for Canvas export",
  "downloading", "done", "failed: ..."). **Abort** cancels the run.
- When the run finishes you get total / succeeded / failed counts, a
  table with one row per course (Exported or Failed, plus the error),
  and a **Download encrypted archive** link. Open the ZIP with the
  `ZIP_PASSWORD` configured on the server (7-Zip and similar tools
  handle AES zips; Windows' built-in extractor does not).
- The archive can be downloaded **once**: the server deletes it right
  after the download finishes. If no course succeeded, no archive is
  produced.

Which Canvas instance is used (test / beta / prod) is fixed for the
whole dashboard process by `CANVAS_ENV`; it is not chosen per run.

## API

All under `/api/download_course_content`.

| Method | Path | Purpose |
|---|---|---|
| POST | `` (empty) | Start a run. Body `{"term_id": 117}` or `{}`. Returns `202 {"job_id"}`. |
| GET | `/{job_id}` | Job status snapshot; once finished, `result` holds `term_id`, `total_courses`, `succeeded`, `failed`, `courses`, `has_archive`, `archive_filename`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/courses` | Per-course rows (`course_id`, `course_code`, `course_name`, `succeeded`, `error`). 409 until the job succeeds. |
| GET | `/{job_id}/download` | The encrypted ZIP (`application/zip`, attachment). 409 if no archive was produced, 410 if already downloaded or discarded. |
| DELETE | `/{job_id}` | Cancel a running job, or discard a finished job's archive. |

Unknown job ids return 404 on every per-job endpoint. No server file
paths appear in any response.

## Configuration

Read by `config.py` (plus the shared Canvas settings).

| Env var | Default | Meaning |
|---|---|---|
| `ZIP_PASSWORD` | **required** | Archive password. Checked before any work starts; missing = the job fails immediately. Never logged or returned. |
| `CANVAS_TERM_ID` | none | Term used when the form's term field is blank. |
| `OUTPUT_ZIP` | `canvas_course_backups.zip` | Archive filename (any folder part is ignored). |
| `EXPORT_CONCURRENCY` | 20 | Course exports in flight at once. |
| `DOWNLOAD_CONCURRENCY` | 20 | File downloads at once. |
| `POLL_INTERVAL` | 2 | Seconds between export-progress checks. |
| `EXPORT_TIMEOUT_SECONDS` | 1800 | A course whose export isn't done after this long is marked failed. |
| `CANVAS_ACCOUNT_ID`, `CANVAS_BASE_URL`/`CANVAS_TOKEN` (or `CANVAS_ENV` pairs) | shared | Which Canvas account and instance to read. |
| `CETL_DATA_DIR` | unset | If set, temp work folders go in `<CETL_DATA_DIR>/tmp` (cleared at startup); otherwise the system temp folder. |

## How it works

> **Writes to Canvas:** each run creates one *content export* record per
> course in Canvas (`POST /courses/:id/content_exports`). It does not
> change course content, settings, or enrollments, but the exports are
> visible in Canvas's export history for each course.

1. Read the term (request or `CANVAS_TERM_ID`) and `ZIP_PASSWORD`;
   fail fast if either is missing.
2. Create a private temp folder for the job.
3. List the term's courses: `GET /api/v1/accounts/:account_id/courses?enrollment_term_id=...`.
   Rows without an id or name are skipped; a null course code becomes `course_<id>`.
4. For every course, concurrently (bounded by `EXPORT_CONCURRENCY`):
   1. `POST /api/v1/courses/:id/content_exports` (`export_type=common_cartridge`).
   2. Poll the returned `progress_url` until completed, failed, or `EXPORT_TIMEOUT_SECONDS`.
   3. `GET /api/v1/courses/:id/content_exports/:export_id` for the attachment URL.
   4. Stream the file to `<code> - <name> - <id>.imscc` (bounded by `DOWNLOAD_CONCURRENCY`).

   Any error for one course (403, 5xx, timeout, network failure) marks
   only that course failed; the rest continue.
5. Zip the successful files into one AES-256 archive (on a worker
   thread so the dashboard stays responsive), then delete the raw files.
6. Keep the archive until it is downloaded once or the job is
   DELETEd. If the run fails or is cancelled at any point, the whole temp
   folder is deleted immediately.

## Files

- `__init__.py` — package marker.
- `routes.py` — FastAPI endpoints (start, status, stream, courses, download, cancel).
- `orchestration.py` — the run pipeline, progress events, and temp-folder cleanup.
- `service.py` — per-course export steps (`export_one`), filename cleaning, archive writing.
- `canvas_ops.py` — the Canvas calls: list courses, start/poll an export, get its URL, download.
- `workspaces.py` — server-side map of job id → temp folder, so paths never reach the browser.
- `config.py` — this tool's env vars.
- `schemas.py` — request/response models.
- `models.py` — `Course` and `ExportResult` dataclasses.
- `exceptions.py` — `ExportFailedError`, `ExportTimeoutError`.
- `metadata.py` — dashboard metadata (name, description, permissions).
- Frontend: `frontend/src/tools/download_course_content/` (page, form, progress, results table, `useDownloadCourseContent` hook).

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/download_course_content tests/api/test_download_course_content_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/download_course_content
```

## Known limitations / TODO

- An archive that is never downloaded nor DELETEd stays on disk until
  the server restarts (only `<CETL_DATA_DIR>/tmp` is cleared at
  startup; the system temp folder is not).
- The archive can be downloaded only once; a dropped browser download
  means re-running the export.
- Job state lives in memory, so a server restart loses running jobs and
  their results.
- Cancelling while the archive is being zipped stops the job, but the
  zipping thread finishes in the background; on Windows the half-written
  ZIP may survive the cleanup until startup.
- Every course export is a full Common Cartridge export in Canvas; large
  terms take a long time and put load on Canvas.
