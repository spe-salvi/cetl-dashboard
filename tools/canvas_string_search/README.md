# Canvas String Search

Finds every place a piece of text appears in one or more Canvas courses: assignments,
discussions, pages, classic quizzes, New Quizzes, module external links, and
announcements. CETL staff use it to track down outdated links or wording before a
term starts or after a vendor/URL change. It has a built-in "library link" mode that
searches for a configured list of library URL fragments (OhioLINK, OPAL proxy, EBSCOhost
and so on) all at once. The tool is **read-only**: it never changes anything in Canvas.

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

4. Open <http://localhost:5173/canvas_string_search>.

**First run:** Read-only. Search one course by SIS ID first.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `canvas_string_search` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Open **Canvas String Search** in the dashboard (`/canvas_string_search`).

Form inputs:

- **Account ID** (optional): the Canvas account used to look up SIS IDs. Blank means `CANVAS_ACCOUNT_ID`.
- **Course SIS IDs**: one per line or comma-separated, e.g. `202610-PHL-212-A`. Duplicates are searched once.
- **Search**: *Custom string*, or *Library link fragments (built-in list)*.
- **Search string** (custom mode only): the text to find. Matching ignores case.
- **Concurrency** (1–20, default 20): how many courses are searched at once.

While it runs, the sidebar shows a progress bar ("Searched 3/10 course(s)"). When it
finishes you see:

- a summary with courses found and items matched, and a warning listing any SIS IDs
  that **could not be found** or **could not be searched** (Canvas returned an error
  for that course). Neither stops the rest of the batch.
- a results table (item, type, course, term, found in, occurrences) that you can filter
  by text and item type. It shows 100 rows per page, and item names link to Canvas.
- **Download Excel**: one sheet, "String Search Results", with columns Course SIS ID,
  Canvas Course ID, Item Name, Item Type, Item URL, Search Term, Found In, Occurrences.

"Found In" is `Title`, `Description` (the body, message, or instructions) or
`Description,Title`. "Occurrences" counts hits in the body plus hits in the title.

## API

All paths are under `/api/canvas_string_search`.

| Method | Path | Purpose |
|---|---|---|
| POST | `` (no suffix) | Start a search. Body: `course_sis_ids` (required, ≥1), `search_type` (`string`/`library`), `search_string` (required in string mode), `account_id`, `concurrency` (1–20). Returns `202 {job_id}`; invalid input returns 422. |
| GET | `/{job_id}` | Job snapshot. The result's `rows` is replaced by `row_count`. |
| GET | `/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then one of `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | All matched rows as JSON. Returns 409 until the job has succeeded. |
| GET | `/{job_id}/download` | The rows as an .xlsx file. Returns 409 until the job has succeeded. |
| DELETE | `/{job_id}` | Cancel a running job. Returns 409 if the job already finished. |

An unknown `job_id` returns 404 on every endpoint.

The job result is `{rows, stats, metrics}`. `stats` holds `search_type`,
`search_terms`, `courses_requested`, `courses_found`, `courses_not_found`,
`courses_failed` and `items_found`.

## Configuration

| Variable | Default | Used for |
|---|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` (or the `CANVAS_ENV` variants) | none | Shared Canvas client (see `CONVENTIONS.md`). |
| `CANVAS_ACCOUNT_ID` | none | Account for SIS lookups when the request has no `account_id`. |
| `LIBRARY_SEARCH_STRINGS` | `ohiolink,fr.opal,proxy.opal,cat.opal,ebscohost` | Comma-separated fragments for library mode. An empty value uses the default. |

## How it works

**Read-only.** Every Canvas call is a GET.

1. `routes.start_search` validates the body (`SearchRequest`) and submits
   `run_string_search` to the shared `JobRegistry`.
2. `orchestration.run_string_search` removes duplicate SIS IDs, picks the search terms
   (the user's string, or every library fragment), and searches the courses
   concurrently, limited by an `asyncio.Semaphore(concurrency)`.
3. For each course and each term, `service.string_find` does the following:
   - Resolves the SIS ID with `GET /api/v1/accounts/:account_id/courses/sis_course_id:<id>`
     (URL-encoded). A 404 means the course is "not found".
   - Fetches the seven item types in parallel. Each list endpoint is fully paginated:
     - `GET /api/v1/courses/:id/assignments`
     - `GET /api/v1/courses/:id/discussion_topics`
     - `GET /api/v1/courses/:id/pages?include[]=body`
     - `GET /api/v1/courses/:id/quizzes`
     - `GET /api/quiz/v1/courses/:id/quizzes` (New Quizzes)
     - `GET /api/v1/courses/:id/modules?include[]=items`
     - `GET /api/v1/announcements?context_codes[]=course_:id`

     If one endpoint errors (for example, New Quizzes is not enabled), that item type is
     treated as empty and the other types are still searched.
   - Matches each item with `_match_row`. The comparison ignores case, and the body is
     checked both as raw HTML (to catch terms inside `href`s) and as stripped text (to
     catch terms written with entities, like `R&amp;D`). Quiz and graded-discussion
     copies in `/assignments` are skipped so the same item isn't counted twice.
   - Removes duplicate rows.
4. After each course, the orchestrator emits a `progress` event. If a course's
   Canvas calls fail (for example, a 403, or a 5xx/timeout that outlasted retries), the
   course is listed in `courses_failed` and the batch continues. Not-found and failed
   courses each produce a `warning` event at the end.
5. The job result (`rows`, `stats`, `metrics`) is served by `/rows`. `/download` builds the
   xlsx with `routes._write_xlsx_to_buffer` (pandas + xlsxwriter).

## Files

- `routes.py`: FastAPI router (the six endpoints) and the xlsx writer.
- `schemas.py`: request/response models (`SearchRequest`, `JobCreated`, `MatchRowResponse`).
- `orchestration.py`: `run_string_search`, the job body. Handles batching, progress, and stats.
- `service.py`: SIS lookup, item fetching, and the matching rules.
- `models.py`: the `SearchType` enum and the `MatchRow` dataclass.
- `config.py`: `StringSearchSettings`, which adds `LIBRARY_SEARCH_STRINGS`.
- `tests/unit/`: service, orchestration, config and model tests. Canvas is faked with `httpx.MockTransport`.
- Route tests: `tests/api/test_canvas_string_search_routes.py`.
- Frontend: `frontend/src/tools/canvas_string_search/`. `SearchPage`, `SearchForm`,
  `ProgressView` and `ResultsTable` are the components, and `useStringSearch` is the job
  hook. Each has a `*.test.js(x)` file next to it.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/canvas_string_search tests/api/test_canvas_string_search_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/canvas_string_search
```

## Known limitations / TODO

- **Module links are matched by title only.** For an `ExternalUrl` module item, only its
  title is searched, not its `external_url`. A library link with a generic title like
  "Article" is missed in library mode. This is carried over unchanged from the
  reference tool.
- Canvas leaves `items` out of `/modules?include[]=items` when a module has too many
  items. Those modules' links are skipped. Fetching `/modules/:id/items` would fix this.
- Library mode re-resolves the course and re-fetches all seven item types for every
  fragment (5× the Canvas calls of a string search). This matches the reference tool. A
  single fetch per course would be much cheaper.
- New Quizzes don't return an `html_url`, so their link is built as
  `<CANVAS_BASE_URL>/courses/:id/assignments/:quiz_id`. The base URL comes from
  `CanvasClient.base_url`.
- Only titles and bodies are searched. Quiz questions, rubric text, syllabus body, files
  and module item types other than `ExternalUrl` are not searched.
