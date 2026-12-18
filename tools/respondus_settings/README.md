# Respondus Settings Audit

Respondus LockDown Browser setup for the courses in one or more Canvas terms
(online, on-ground, or both), in two parts:

- **Audit** checks each course and changes nothing: that the LockDown
  Browser tab is turned on in course navigation, that practice ("Test out")
  quizzes exist for whichever quiz engines (Classic / New Quizzes) the
  course's real Respondus exams use, and that the standard student-facing
  Respondus items the course needs exist, sit in a published module, and are
  published themselves.
- **Update** makes those fixes in Canvas for courses with Respondus exams: it
  prepares a plan, you look it over (and leave out any course), then one
  click applies it.

Respondus has no public API, so everything Update does is on the Canvas
side. Whether a quiz requires LockDown Browser is set in Respondus (the
course's LockDown Browser tab); the outcome lists the practice quizzes it
copied in, to check there.

CETL staff run it at the start of a term (or before exams).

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

**First run.** Audit and Prepare only read. A Prepare for Fall 2026 (term
121) found 82 online courses with Respondus exams, 25 of them needing 73
changes, and 78 on-ground ones, 44 needing 167. **Apply writes to Canvas**:
the first time, untick all but one course and check it with an audit.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `respondus_settings` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/respondus_settings`** ("Respondus Settings Audit"), with
**Audit** and **Update** tabs. Both take the same form; the terms and courses
carry over between the tabs.

| Field       | Meaning                                                                  |
|-------------|--------------------------------------------------------------------------|
| Terms       | Required. One or more terms, picked by name from the dropdown. |
| Courses     | Online only (default), On-ground only (includes hybrid), or Both. Online means `-OL-` in the SIS course id. |

### Audit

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
  - **Items**: one row per standard item per course (every copy found): Item
    Name, In Modules, Module Published, Item Published, Item Exists, Item
    Type. Missing items appear with Item Exists = FALSE.
  - **Course Summary**: the same data as the on-screen table.

### Update

1. Switch to the **Update** tab, pick the terms and courses, and click
   **Prepare update**. Nothing changes in Canvas yet.
2. The plan lists every course with Respondus exams that needs changes:
   a box to leave it out (or **Untick all** / **Tick all**), its changes in
   order, and what the audit finds now. Below, the courses already set up
   and any that couldn't be read. Courses without Respondus exams are only
   counted: they are never changed.
3. Click **Apply update**. Courses are done six at a time; a practice-quiz
   copy takes a minute or two.
4. The outcome lists every change with ✓ or ✕ (and Canvas's error), and,
   per course, what to check by hand, with a link to its LockDown Browser
   tab. Run an audit of the same terms to confirm.

Courses marked **Check by hand** (in the plan, before Apply, and again in
the outcome) need a person: see "Renamed practice quizzes" below.

A plan can be applied once, within an hour of preparing it (after that,
prepare again). Apply reads each course again just before changing it, so a
course fixed by hand in the meantime isn't changed twice.

### Trying it on Beta or Test

The **Canvas** buttons at the top of the form (Live / Beta / Test) choose
which Canvas an Audit or Prepare reads; the choice carries over between
the two tabs. Apply always runs on the Canvas its plan was prepared on, so
a plan made on Beta can't change Live. The results, plan and outcome say
"Canvas Beta (…), not live" when they aren't from Live, the buttons read
"Run audit on Beta", "Prepare update on Beta" and "Apply update on Beta",
and the Excel file is named `respondus_settings_beta_….xlsx`.

Beta and Test are copies of Live from their last refresh (Beta weekly, Test
every few weeks), with the same course, term and account ids, so the source
course (1411) is there too. Courses and changes made in Live since then
aren't, and the refresh wipes whatever a run changed. A button is greyed
out ("Not configured") when its instance can't be worked out (see
Configuration).

### What a course needs

A course with at least one real Respondus exam (a quiz whose title contains
"Respondus" and that isn't its practice quiz, see below) needs:

| Item                                                                        | Needed when          | Recognised as                                   |
|-----------------------------------------------------------------------------|----------------------|-------------------------------------------------|
| Respondus Lockdown Browser Download                                         | always               | Page title or module link containing "Download" |
| Lockdown Browser Intro Video for Students                                   | always               | Page title or module link containing "Video"    |
| Respondus Lockdown Browser Quick Start Guide Classic Quizzes                | a Classic exam       | File name containing "Guide Classic" or "Instructure-Student" |
| RLDB-QuickStartGuide-CanvasNewQuizzes-Student                               | a New Quizzes exam   | Any other file name containing "Guide-"        |
| Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam | a Classic exam | Classic quiz titled with "Test out"; failing that, the Classic quiz in the Respondus module |
| Test out Respondus New Quizzes - Requires Respondus LockDown Browser + Webcam     | a New Quizzes exam | New Quiz titled with "Test out"; failing that, the New Quiz in the Respondus module |

plus the LockDown Browser tab turned on. Each item must be published and in
a published module. The audit judges only these items, each by its
best-placed copy: a stray second copy of a guide in Files, or a Classic guide
left in a New Quizzes-only course, isn't an error. A course without
Respondus exams needs no items (the tab rule still applies to every course).

So a course keeps the guide and practice quiz of Classic only when it has
a Classic exam, of New Quizzes only when it has a New Quizzes exam, and
both when it has both; Update deletes the others.

The practice-quiz rules (e.g. "Classic Practice Quiz is Missing!", "Extra New
Practice Quiz Present!") compare the practice quizzes with the exam engines.

#### Renamed practice quizzes

Instructors sometimes rename the practice quiz ("Respondus Lockdown Browser
Sample Exam", "Test Respondus on your device"). For each engine:

- A quiz titled "Test out…" is the practice quiz.
- With none, that engine's quiz in the Respondus module is taken to be the
  practice quiz (and isn't counted as an exam). The plan marks the course
  **Check by hand**, naming the quiz. A "Test out" quiz wins because some
  courses keep a real exam in that module too (CAT-310-A, 2026).
- With neither, the practice quiz is copied in, even when the course has a
  quiz that looks like one ("PRACTICE RESPONDUS EXAM", "… Sample Exam …":
  an exam title with practice, sample, demo or try out). Then the course is
  marked **Check by hand**: if that quiz is a practice quiz, delete one of
  the two.

The engine is the one Canvas lists the quiz under, whatever its title says:
a New Quiz titled "Test out Respondus Classic Quizzes" is the New Quizzes
practice quiz.

### What Update does

For each course with Respondus exams, in this order:

1. **Tab.** Turns the LockDown Browser tab on if it is off. A course whose
   navigation doesn't list the tool gets a note instead.
2. **Module.** Uses the course's first module whose name mentions Respondus
   or Lockdown, publishing it if needed. With none, creates "Respondus
   Lockdown Browser" right after the first module named "Course
   Information…" or "Start Here…" (else at the top), and publishes it. Only
   when something has to go in it.
3. **Missing items** are added to that module:
   - the Download and Intro Video links, with the source module's titles and
     URLs, published;
   - the guide PDFs, copied from the source course into the course's top
     Files folder (renamed if the name is taken);
   - the practice quizzes, copied from the source course with a selective
     course copy (Classic by quiz id, New Quizzes by assignment id), waited
     for, published, and listed in the outcome to check in LockDown Browser.
4. **Existing items** that aren't in a published module (in none, or only
   in an unpublished one, often "Online Instructor Resources [DO NOT
   PUBLISH]") are added to the module too; the other module is left alone.
   A link is added as a new published link with the same URL.
5. **Publishing.** Unpublished items are published (pages, Classic quizzes,
   New Quizzes as assignments; files are unhidden and unlocked; links
   through their module item).
6. **What the course doesn't need is deleted.** For an engine no exam
   uses: every copy of its guide in Files (recognised by the file's own
   name; a module title is used only for a guide in the Respondus module
   the Files search didn't find), and its "Test out" practice quiz,
   published or not, with any student attempts. Each is taken out of every
   module first. Deleted content can be restored for a while from the
   course's `/undelete` page. A practice quiz known only by sitting in the
   module is never deleted, only marked **Check by hand**.

Left as they are, with a note: anything the source course has no copy of.
Courses without Respondus exams are never changed, even when their module
holds practice quizzes (their exams may not be built yet).

The **source course** is CETL's **E-Learning File Sharing** course
(`SND-Elearning`, id 1411), whose "Respondus Lockdown Browser" module holds
the two links, both guides and both practice quizzes. Change what courses
get by changing that module; it is read at every Prepare and Apply.

## API

All under `/api/respondus_settings`.

| Method | Path                 | Purpose                                                                 |
|--------|----------------------|-------------------------------------------------------------------------|
| GET    | `/instances`         | The Canvas instances a run can use: `[{key, label, host, configured}]` for live, beta and test (no tokens). |
| POST   | ``                   | Start an audit. Body `{ "term_ids": [int, ...], "delivery": "online", "instance": "live" }`; `delivery` is `online` (default), `on_ground` or `all`; `instance` is `live` (default), `beta` or `test`. Returns `202 { job_id }`; 422 if `term_ids` is empty/missing or the instance isn't configured. The result carries `instance` (`{key, label, host}`). |
| POST   | `/plan`              | Prepare an update. Same body as an audit. Returns `202 { job_id }`. |
| POST   | `/apply`             | Apply a plan, on the plan's instance: `{ "plan_job_id", "skip": [course id, ...] }`. 409 for a plan that isn't finished, is over an hour old or was already applied; 422 for a skipped course not in the plan, or none left. |
| GET    | `/{job_id}`          | Job status snapshot. The audit's sheets are collapsed to `errors_count` / `items_count` / `summary_count`, a plan's courses to `courses_count`; `stats` is kept. |
| GET    | `/{job_id}/stream`   | Server-Sent Events: `start`, `progress`, `warning` (one per course that couldn't be read), then `result`, `error` or `cancelled`. |
| GET    | `/{job_id}/rows`     | An audit's Course Summary rows as JSON (409 until it has succeeded, or for a plan). |
| GET    | `/{job_id}/download` | An audit's three-sheet xlsx (409 until it has succeeded, or for a plan). |
| GET    | `/{job_id}/plan`     | A prepared plan: `{ terms, delivery, source, courses, stats }`; each course with `actions` (`kind`, `label`, …), `notes`, `issues`, `engines`. |
| GET    | `/{job_id}/outcome`  | What Apply did: `{ source, courses, stats }`; each course with `steps` (`label`, `ok`, `error`), `notes` and `ldb_url`. |
| DELETE | `/{job_id}`          | Cancel a running audit or Prepare (409 if it already finished).        |

Unknown job ids return 404 on every endpoint.

## Configuration

Shared settings from `elearning_shared.config`:

| Variable            | Use                                                        |
|---------------------|------------------------------------------------------------|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Canvas instance and API token (or the `_TEST`/`_BETA`/`_PROD` pair chosen by `CANVAS_ENV`). Update needs rights to edit courses and copy content. |
| `CANVAS_ACCOUNT_ID` | Root account whose courses are listed per term (the same id on Beta and Test). |
| `CANVAS_BASE_URL_BETA`, `CANVAS_BASE_URL_TEST` | Optional. Beta's and Test's URLs. Without them they follow Instructure's naming from the live URL (`school.instructure.com` → `school.beta.instructure.com` / `school.test.instructure.com`); a live URL of another form leaves them not configured. |
| `CANVAS_TOKEN_BETA`, `CANVAS_TOKEN_TEST` | Optional. Tokens for Beta and Test; without them the live `CANVAS_TOKEN` is used, which works there when it was made before the last refresh. |

Choosing Beta or Test is an exception to the dashboard's "no Canvas instance
choice" convention (`CONVENTIONS.md`), shared with Catechism Assessment
through `elearning_shared.canvas_instances` and the frontend's
`CanvasInstancePicker` / `InstanceBanner`. Beta and Test runs don't use the
dashboard's persistent cache, whose keys don't include the host.

The tool's own (`config.py`), all optional:

| Variable                          | Default | Use |
|-----------------------------------|---------|-----|
| `RESPONDUS_SOURCE_COURSE_ID`      | 1411    | The course Update copies guides and practice quizzes from. |
| `RESPONDUS_COPY_POLL_SECONDS`     | 3       | Seconds between checks on a practice-quiz copy. |
| `RESPONDUS_COPY_TIMEOUT_SECONDS`  | 600     | How long to wait for one course's practice-quiz copy (and a New Quiz's content) before reporting it failed. |

## How it works

### Reading (Audit and Prepare)

Every request is a GET.

1. `RespondusSettingsService.list_courses` lists each term's published courses with
   `GET /api/v1/accounts/:account_id/courses?enrollment_term_id=…&published=true&per_page=100`.
   Unpublished courses are skipped: most are unused section shells students never see.
   `delivery` then picks the sections: `online` keeps those whose SIS course id
   contains `-OL-` (e.g. `202610-PHL-212-OL-C`), `on_ground` keeps every other
   section (hybrid included), `all` keeps both. This is matched locally, not
   with Canvas's `search_term`, which also matches course names. Courses with
   no SIS id (sandboxes, training shells) are skipped in every mode.
   Pagination goes through the shared `CanvasClient`, which reissues the
   original parameters for each page instead of trusting Canvas's Link header.
   A failure here fails the whole job (there is nothing to audit without the
   course list).
2. Each course is read concurrently (20 at a time) by `service.read_course`
   with 7 uncached calls, all `per_page=100`:
   - `GET /api/v1/courses/:id/tabs`: is the "LockDown Browser" tab turned on in Settings >
     Navigation? Canvas lists every tab to an admin token, turned off or
     not, so the tab only counts if it isn't `hidden`. Its `visibility` is
     ignored: Respondus's link is instructor-facing, so Canvas reports it as
     `admins` either way.
   - `GET /api/v1/courses/:id/quizzes` and `GET /api/quiz/v1/courses/:id/quizzes`:
     Classic and New Quizzes, used both for the exam/practice rules and to
     find the practice-quiz items.
   - `GET /api/v1/courses/:id/pages?search_term=Lockdown`: download/video pages.
   - `GET /api/v1/courses/:id/files?search_term=Quick Start` and `…=QuickStart`:
     the quick-start guides.
   - `GET /api/v1/courses/:id/modules?include[]=items`: external-URL links,
     plus which module (and whether it is published) each found item lives in.
     An item in several modules counts the first published one.
3. `service.evaluate_course` applies the rules (no calls). Errors are
   collected per item (not per course), deduplicated and sorted. This fixes
   the reference tool's bug where only the last item processed decided the
   course's publication verdict.
4. If one course fails (403, 5xx after retries, network timeout, an unexpected
   payload), it becomes an `Audit failed: …` row in Errors (a "could not be
   read" course in a plan), a `warning` event, and a count in
   `stats.api_errors`. The rest of the run continues.
5. The audit sorts its results by course name and returns `{ errors, items,
   summary, stats, metrics }`. Prepare reads the source course's module
   first (a job error if it can't be read or has no Respondus module), then
   turns each course with exams into its changes with
   `planning.plan_course`. Cancelling either job cancels the course reads
   still in flight.

### Applying

`update.run_respondus_apply` re-reads the source course, then each chosen
course (six at a time): `read_course` again, `plan_course` again, then the
writes. Each write is a step with its outcome; a failure never stops the
run, and a step that depends on a failed one (placing items when the module
couldn't be created) is recorded as skipped.

| Change | Call |
| --- | --- |
| Tab on | `PUT /courses/:id/tabs/:tab_id` `hidden=false` |
| Module | `POST /courses/:id/modules` (`module[name]`, `module[position]`), then `PUT …/modules/:id` `module[published]=true` |
| Guide | `GET /courses/:id/folders/root`, then `POST /folders/:root/copy_file` (`source_file_id`, `on_duplicate=rename`) |
| Practice quiz | `POST /courses/:id/content_migrations` (`migration_type=course_copy_importer`, `settings[source_course_id]`, `select[quizzes][]` / `select[assignments][]`), polled until `completed`; the copy is the new "Test out" quiz (or assignment) that wasn't there before; a New Quiz is then polled until it is no longer `migrating` |
| Module item | `POST /courses/:id/modules/:module_id/items` (`ExternalUrl` with `external_url` and `new_tab`, or `File` / `Quiz` / `Assignment` with `content_id`, or `Page` with `page_url`) |
| Publish | pages `wiki_page[published]`, Classic quizzes `quiz[published]`, New Quizzes `assignment[published]`, files `PUT /files/:id` `locked=false&hidden=false`, links `PUT …/items/:id` `module_item[published]` |
| Delete | `DELETE /courses/:id/modules/:module_id/items/:item_id` for each module holding it, then `DELETE /files/:id`, `DELETE /courses/:id/quizzes/:id` (Classic) or `DELETE /courses/:id/assignments/:id` (New Quizzes) |

## Files

| File               | Role                                                                 |
|--------------------|----------------------------------------------------------------------|
| `routes.py`        | FastAPI router: audit, plan, apply, cancel, status, stream, rows, download, plan, outcome; the xlsx writer. |
| `schemas.py`       | Pydantic request bodies and row response models.                    |
| `orchestration.py` | The audit job, and `audit_courses` (the concurrent course reading shared with Prepare). |
| `service.py`       | `RespondusSettingsService` (course listing), `read_course` / `evaluate_course`, which items a course needs, and the error rules. |
| `models.py`        | `RespondusItem`, the six standard item names, and the matching rules for each Canvas object type. |
| `planning.py`      | The update's rules: the source course's items and what one course needs (no Canvas calls). |
| `update.py`        | `run_respondus_plan`, `run_respondus_apply` and `RespondusWriter` (the Canvas writes). |
| `config.py`        | The source course and copy-wait settings. |
| `tests/unit/`      | Unit tests for models, service, orchestration, planning, and Prepare/Apply against a fake Canvas (`httpx.MockTransport`). |
| `frontend/src/tools/respondus_settings/` | Page with the Audit / Update tabs, form, progress card, results table, plan and outcome views, and the `useRespondusAudit` / `useRespondusUpdate` hooks. |

## Testing

```
.\.venv\Scripts\python.exe -m pytest tools/respondus_settings tests/api/test_respondus_settings_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/respondus_settings
```

## Known limitations / TODO

- Apply has been tested against a fake Canvas and its plans against live
  data, but not yet run against a real Canvas: do the first run on Beta or
  Test, then on one course in Live. The selective course copy of a single
  practice quiz is the part most worth watching.
- Respondus has no public API: LockDown Browser settings on a quiz can't be
  set or checked from here. A copied practice quiz may not require LockDown
  Browser until someone opens the course's LockDown Browser tab.
- Apply can't be stopped halfway (only Prepare can be cancelled), and it
  can't be undone from the dashboard.
- The new module goes after "Course Information" / "Start Here"; a course
  that keeps its Respondus items in a weekly module (no module named
  Respondus or Lockdown) gets a new module for the missing ones.
- Matching is by keyword in titles/filenames, ported from the reference
  tool. Renamed links, pages and guides won't be recognised (renamed
  practice quizzes are, when they sit in the Respondus module), and an
  unrelated page whose title mentions "Lockdown" and "Video" will be.
- The audit's module membership compares an item's id to both a module
  item's `content_id` and its own `id`, as the reference did. Ids from
  different Canvas object types can in principle collide and give a false
  "in module" (Update's planning matches by type).
- The error message wording ("A Page is not Published!") is generic for every
  item type, kept for continuity with historical reports. The Errors sheet
  doesn't say *which* item a publication message refers to (use the Items sheet).
- The tab rule applies to every course, with or without Respondus exams;
  Update only turns the tab on in courses with exams.
- Canvas omits `items` for very large modules in `include[]=items`; links or
  items inside such a module won't be seen.
- If the New Quizzes API isn't available for a course, that course is
  reported as `Audit failed` rather than "no New Quizzes".
- A bad term ID that makes the course listing fail stops the whole job; it is
  not skipped with a warning.
- Concluded courses in the term are still audited.
- "Online" means `-OL-` in the SIS course id. An online section named
  differently counts as on-ground. A course without an SIS id is never audited.
