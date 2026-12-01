# LPI Management

Builds the **IASystems course-evaluation Request List** for a term. CETL staff
run it once the term's Section Master export is ready. They give it the raw
Section Master, the Online Natural Science Core course list and (optionally)
past terms' evaluation-list CSVs. It assigns each section an evaluation
**Form**, computes the **OpenDate / CloseDate / ReportsAvailable** window,
looks up each instructor's name in Canvas, and returns a zip of upload-ready
CSVs split into Gaming / Online / On-Ground. Co-taught sections can't be
assigned automatically, so it lists them in a separate workbook for manual
review.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN` (for instructor names only).
3. Also needed:
   - The term's Section Master export and the Online Natural Science Core list (plus, optionally, past evaluation-list CSVs), uploaded on the page. Stored files go in `<CETL_DATA_DIR>\data\lpi_management\`; they contain staff data: never commit them.
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/lpi_management>.

**First run:** Read-only (nothing is written to Canvas). Check the output zip before uploading it to IASystems.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `lpi_management` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/lpi_management`** (LPI Management).

**Stored files** card (saved on the server and reused by every run):

- **Section Master**: the raw Section Master Excel export (sheet `Sheet1`, or
  the first sheet if there's no `Sheet1`).
  Replace it whenever a new export is produced.
- **Nat Sci Core list**: Excel with columns `crs_comp1` (subject) and
  `crs_comp2` (number), e.g. `BIO` / `122`.
- **Historical evaluation CSVs**: one per past term (e.g.
  `evaluation_list_Fa25.csv`) with columns `Term, Year, InstructorID,
  CourseAbbrev, CourseNumber, Section, Form`. Uploading a file with the same
  name replaces that term.

Every upload is parsed before it's saved. A file that can't be read is
rejected with an error message and nothing is stored.

**Run** card: optionally attach a Section Master or Nat Sci Core override
(used for this run only, without replacing the stored file) and any extra
history CSVs (added to the stored ones for this run). **Run & download** is
enabled once a Section Master and a Nat Sci Core list are available from
either place.

**Output:** `lpi_management_request_lists.zip` containing

| File | Contents |
|---|---|
| `request_list_gaming.csv` | Sections whose Section has a `GA` token (Austria) |
| `request_list_online.csv` | Sections with an `OL` token |
| `request_list_on_ground.csv` | Everything else (including Hybrid) |
| `multi_instructor_review.xlsx` | Only if any section has 2+ distinct instructors. Sheet `Needs Review`, one row per instructor, with the Form/dates each would get alone |

Each CSV has the IASystems "Request List" columns `CourseID, CourseAbbrev,
CourseNumber, Section, CourseType, InstructorID, LastName, FirstName, Form,
OpenDate, CloseDate, ReportsAvailable`, with dates as `MM/DD/YY`. After the
download, the page shows a run summary (row counts per file, number of
sections held back).

## API

All under `/api/lpi_management`. Everything is synchronous: there is no job
or progress stream.

| Method | Path | Purpose |
|---|---|---|
| GET | `/files` | List stored files: `{nat_sci_core, section_master, history[]}` (`name`, `size_bytes`, `uploaded_at`) |
| POST | `/files/nat_sci_core` | Validate and save the Nat Sci Core list (form field `file`); 422 if unreadable |
| DELETE | `/files/nat_sci_core` | Remove it |
| POST | `/files/section_master` | Validate and save the Section Master (form field `file`); 422 if unreadable |
| DELETE | `/files/section_master` | Remove it |
| POST | `/files/history` | Validate and save one or more history CSVs (form field `files`, repeated); one bad file rejects the batch with 422 |
| DELETE | `/files/history/{filename}` | Remove one history CSV; 404 if not stored |
| POST | `/run` | Multipart: optional `section_master`, `nat_sci_core`, `history_files[]`. Returns the zip (`application/zip`) with a JSON `X-Lpi-Summary` header. 422 if a required file is missing or unreadable, or an attached history CSV can't be read, 502 on a Canvas error, 500 on any other pipeline failure |

## Configuration

| Setting | Default | Purpose |
|---|---|---|
| `LPI_MANAGEMENT_DATA_PATH` | unset | Folder for stored files; overrides the next two |
| `CETL_DATA_DIR` | unset | If set, stored files go in `<CETL_DATA_DIR>/data/lpi_management/` |
| (neither set) | `data/lpi_management/` | Relative to the backend's working directory |
| Canvas credentials | shared settings | `CANVAS_BASE_URL` / `CANVAS_TOKEN` (or the `CANVAS_ENV` pair) via the dashboard's shared Canvas client |

Business rules (date offsets, modality tokens, CourseType codes, output
filenames, the no-match Form `X`) are constants in `config.py`, not env vars.

## How it works

**Read-only against Canvas.** The only Canvas call is a user lookup. It never
writes to Canvas, and IASystems uploads are done by hand from the zip.

1. **Load inputs** (`routes.py`): each of Section Master and Nat Sci Core
   comes from this request's upload if attached, otherwise from storage. Stored
   history CSVs are merged with any uploaded this run (an upload wins on a
   filename clash).
2. **Clean the Section Master** (`ingestion/section_master.py`): read with
   `keep_default_na=False` so the night-class Section `NA` isn't read as
   blank. Sections with 2+ distinct instructors are pulled out for review,
   duplicate rows collapse to one per `SIS_ID`, and cross-listed children
   (`SIS_ID_parent` set) are dropped.
3. **Build rows** (`core/request_list.py`): the Section is derived from
   `SIS_ID` (e.g. `202610-THE-101-OL-A` gives `OL A`). Modality comes from its
   tokens (`OL` Online, `HY` Hybrid, otherwise On-Ground). Online sections get
   **L15** if the course is in the Nat Sci Core list, else **L9**.
4. **Match history** (`core/form_matching.py` with
   `ingestion/eval_history.py`): for On-Ground/Hybrid sections the Form is
   (1) this instructor's most recent Form for the same course and modality,
   else (2) the most recent term's Form for the same course and modality (the
   earliest section letter wins ties), else **X**.
5. **Look up instructors in Canvas** (`canvas_ops.py`): one
   `GET /api/v1/users/sis_user_id:{id}` per distinct `LEAD_INSTRUCTR_ID`, up
   to 20 at a time. `sortable_name` ("Last, First") becomes LastName/FirstName.
   A 404 leaves the name blank; any other Canvas error fails the run (502).
6. **Assemble** (`core/request_assembly.py` with `core/dates.py`): map
   modality to CourseType (On-Ground 1, Online 2, Hybrid 3) and compute dates
   from `FIRST_BEGIN_DTE` / `LAST_END_DTE`:

   | | On-Ground (incl. Hybrid) | Gaming (`GA`) | Online (`OL`) |
   |---|---|---|---|
   | CloseDate | end − 7 days | end − 5 days | end − 2 days |
   | ReportsAvailable | end + 10 days | end + 14 days | end + 10 days |
   | OpenDate | CloseDate − 11% of course length (rounded up) | CloseDate − 7 days | CloseDate − 11% of course length (rounded up) |

7. **Review file** (`core/multi_instructor_review.py`): each co-instructor
   row gets the Form and dates it would get as a single-instructor section,
   matched against that instructor's own history.
8. **Split and zip** (`core/output_split.py`, `routes.py`): reformat dates
   as `MM/DD/YY`, split by Gaming/Online/On-Ground, and zip with the review
   workbook.

## Files

- `routes.py`: FastAPI router; stored-file endpoints and the synchronous `/run`
- `pipeline.py`: `run_pipeline`, which chains steps 3 to 7
- `storage.py`: on-disk storage for the three input kinds (atomic write, retried on Windows file locks)
- `canvas_ops.py`: concurrent instructor-name lookup by SIS user ID
- `config.py`: business constants (date offsets, tokens, codes, filenames)
- `schemas.py`: response models (`StoredFileOut`, `RunSummary`)
- `exceptions.py`: tool exceptions on the shared `ElearningError` hierarchy
- `metadata.py`: dashboard metadata for this tool
- `ingestion/section_master.py`: Section Master loading and cleanup
- `ingestion/eval_history.py`: history CSV loading, modality, and recency key
- `core/modality.py`: Section-token rules and Section-from-SIS_ID parsing
- `core/request_list.py`: per-section rows, Nat Sci Core loading, online Form
- `core/form_matching.py`: two-pass history Form matching
- `core/dates.py`: evaluation-window date rules
- `core/request_assembly.py`: reshape into the IASystems Request List columns
- `core/multi_instructor_review.py`: suggested Form/dates for co-taught rows
- `core/output_split.py`: CSV date formatting and the three-way split
- Frontend: `frontend/src/tools/lpi_management/LpiManagementPage.jsx`

## Testing

```powershell
# Backend (unit + route tests)
.\.venv\Scripts\python.exe -m pytest tools/lpi_management tests/api/test_lpi_management_routes.py -m "not integration" -q -p no:cacheprovider

# Frontend (from frontend/)
npx vitest run src/tools/lpi_management
```

Route tests point `storage.DATA_DIR` at a temp folder, so they never touch
the real stored files. Canvas is always faked (`httpx.MockTransport` or a
patched `fetch_instructor_names`).

## Known limitations / TODO

- A section with a "GA" or "OL" token anywhere in its Section is classified
  that way. A section with both is treated as Online.
- Instructor lookup is not cached, so every run re-queries Canvas for every
  distinct instructor.
- Stored files have no locking. Each save is atomic (temp file, then
  replace), so two people saving at once can't corrupt a file, but the last
  save wins.
- No per-run audit trail: the zip isn't kept on the server after download.
