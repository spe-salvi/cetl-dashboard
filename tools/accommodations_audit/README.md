# Accommodations Audit

Two separate reports about testing accommodations on Canvas quizzes
(Classic Quizzes and New Quizzes):

1. **Compare to Center for Student Success report.** CETL staff upload the
   Center for Student Success (CAS) approved-accommodations report once. Each audit then checks
   a term, a course, a quiz, or a student against it, for the three things
   CAS approves that Canvas can show: **extra time**, **split tests** (a
   test divided into parts, usually taken on separate days) and **spell
   check**. It flags approvals that Canvas is **missing**, extra time Canvas
   has with **no approval**, and anything it couldn't match cleanly. Run it
   at the start of a term and again after accommodation letters change.
2. **Extensions & attempts.** A stand-alone list of every student who has
   been given a **date extension** (a per-student "Assign to" override whose
   dates are later than the student would otherwise get: their section's
   dates, or everyone's) or **additional attempts** on a
   quiz. Plain assignments aren't included.
   CAS doesn't approve these, so there's nothing to compare against: it's
   just what instructors have set. Run it as needed.

> **Read-only.** The tool never changes anything in Canvas. It does log in
> to Canvas in a headless browser as the backdoor admin account (to read
> New Quiz extra time and Moderate-page attempts, which the REST API
> doesn't expose), so that account's credentials must be configured.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs: `CANVAS_BASE_URL`, `CANVAS_TOKEN`, `CANVAS_ACCOUNT_ID`. For New Quizzes (extra time in the comparison, attempts in the extensions report) also the admin login (`CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD`, plus `CANVAS_ADMIN_TOTP_SECRET` if that account has MFA).
3. Also needed:
   - Chromium for the automatic Canvas login, installed once with `.\.venv\Scripts\python.exe -m playwright install chromium`. Only needed when New Quizzes are checked; a Classic-only run never logs in.
   - The CAS approved-accommodations report (.xlsx), uploaded once on the page. It's stored in `<CETL_DATA_DIR>\data\accommodations_audit\` and contains student data: never commit it.
4. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

5. Open <http://localhost:5173/accommodations_audit>.

**First run:** Audit one course or one student before a whole term.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `accommodations_audit` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

Dashboard page: **`/accommodations_audit`** ("Accommodations Audit").

Pick a report with the two cards at the top of the page. Each keeps its own
results, so you can switch back and forth.

### Compare to Center for Student Success report

**1. CAS approved accommodations (sidebar, top).** Upload the CAS `.xlsx`
export. It is validated and stored, and every later audit is compared
against it automatically. The card shows the file name, upload time, and
how many rows are approved and relevant to Canvas. "Replace report" swaps
it; "Remove" deletes it.

**2. What to check.** Each scope field takes a Canvas ID *or* a name:

| Field | Meaning |
|---|---|
| Term | Term ID (`117`) or part of a term name (`Spring 2026`). Every matching term is used. |
| Course | Course ID, or a name/code/SIS ID searched within the term. A course *name* needs a term as well; without one the form and the API refuse it. |
| Quiz | Quiz ID or part of a title. Needs a course. |
| User | Canvas user ID, or a name/login/SIS ID search. Every matching user is audited. |
| Engine | Both engines (default), Classic only, or New only. |
| Check these accommodations | Extra time, Split test, Spell check (all on by default). |

At least one scope field is required. With a report stored and **only a
term** entered, the audit covers just the courses the report lists for that
term. Tick **"Sweep the entire term"** to audit every course instead; this
is slower, but it also finds extra time in courses the report doesn't
mention. Any course, quiz or user search audits only what you entered.
Only the CAS rows for the ticked accommodations are compared.

**3. Results.** A progress bar runs while courses are audited. It moves
quiz by quiz and names the course and quiz count ("THE-213-OL-C (Classic
quizzes): quiz 5 of 19"); the numbers under it are finished course steps,
one per course per engine. Then a
summary card shows rows found, run time, Canvas API calls, and cache hit
rate. If some New Quizzes couldn't be read, a warning box lists them, so
"no accommodations found" is never silent. Two tabs follow:

- **Center for Student Success comparison**: counts of OK / Missing / Extra / Needs review, and a
  findings table. The table defaults to "Needs attention" and can be
  filtered by kind or text. If no report was stored when the audit ran,
  this tab instead lets you upload a report for a one-off comparison.
- **Canvas settings read**: one row per student per quiz for extra time,
  plus one row per New Quiz essay item for spell check. You can filter by
  text, type and status. **Download Excel** gives the rows as
  `accommodations_audit_<id>.xlsx`, with an "Audit" sheet and, when there
  are findings, a "Report comparison" sheet.

Finding kinds:

- **ok**: approved, and Canvas has it.
- **missing**: approved, but Canvas doesn't have it (the headline finding).
- **extra**: extra time set in Canvas, but no approval was found.
- **possible_match** (split test only): a quiz that might be the student's
  split copy but doesn't follow the naming convention. Check it.
- **ambiguous_course**: the student has a course with the same subject and
  number but a different section. Check it manually.
- **unmatched_student**: the student's SIS ID isn't in any audited row.
- **course_not_in_scope**: the student was found, but not in that course,
  the course text couldn't be parsed, or that type wasn't evaluated there.

**Split tests** have no Canvas setting. The instructor makes a copy of the
exam per part for the student, titled by convention with the original name,
the student's name and the part (`Midterm Exam - Joe Smith (Part 1)`). The
tool reads the course's quiz list and grades each quiz:

| Finding | When |
|---|---|
| ok | The title has the student's first **and** last name and a part ("Part 1", "Pt. 2", "Part II", "Day 1", "1 of 2", "1/2", "second half"), **or** the quiz is assigned only to this student and its title has a part. |
| possible_match | Only one signal: assigned only to this student but no part in the title; the last name and a part but not the first name; or the full name but no part. Shown only when nothing is a clear match. |
| missing | The course has graded quizzes, but none of them looks like the student's copy. The copies may not have been made yet. |

"Assigned only to this student" means the quiz isn't assigned to Everyone
and its only override names just that student. Names are matched as whole
words, ignoring case, accents and hyphens.

Spell check is a per-quiz setting in Canvas, so its findings say whether
the quiz has spell check on for anyone, not for one particular student.

### Extensions & attempts

**Where to look.** The same Term / Course / Quiz / User fields and Engine
choice; no CAS report and no accommodation types. **Run report** lists, one
row per student per quiz:

- **Date extension**: the student has an "Assign to" override on the quiz
  whose due or available-until date is **later than they would otherwise
  get** (or removes the close date). When the quiz has dates set per
  section, that means later than the student's own section's dates (the
  latest, if they're in more than one section); otherwise, later than
  everyone's. Details show the student's dates and the usual due date,
  labelled "their section" or "everyone"; the Excel sheet has the same in
  "Usual dates from", "Usual due" and "Usual available until". Left out:
  overrides that keep the same dates or pull them earlier (in live data
  most overrides were these), and quizzes the student can see only through
  their own override, such as split-test or make-up copies, which have no
  usual dates to compare to.
- **Additional attempts**: extra attempts above zero. Classic quizzes: the
  student's quiz submission. New Quizzes: the participant record the
  Moderate page writes to (read through the browser login), or the
  submission, whichever is larger, so students given attempts before they
  started are included too. If the login fails, New Quizzes fall back to
  the submission and the page shows a warning.

The table can be filtered by kind and text. **Download Excel** gives
`quiz_extensions_attempts_<id>.xlsx`, one "Extensions & attempts" sheet with
plain-language columns.

## API

All under `/api/accommodations_audit`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/report` | Stored report details, or `{"report": null}`. |
| POST | `/report` | Upload (multipart field `file`) and store a report, replacing the old one. 422 if it isn't a readable `.xlsx` with the expected header; the old report is kept. |
| DELETE | `/report` | Remove the stored report. |
| POST | `` | Start a CAS comparison audit. Body: `AuditRequest` (`term`, `course`, `quiz`, `user`, `sweep_term`, `engine`, `types` from `extra_time` / `split_test` / `spell_check`). Returns `{job_id}` (202). 422 for no scope, a quiz without a course, or no types. |
| POST | `/extensions` | Start the extensions & attempts report. Body: `ExtensionsRequest` (`term`, `course`, `quiz`, `user`, `engine`). Returns `{job_id}` (202). Same 422 rules. Followed with the same `/{job_id}…` endpoints below. |
| GET | `/{job_id}` | Job snapshot. `result.rows` becomes `row_count`, `reconciliation` becomes `has_reconciliation`, and `quiz_catalog` is left out. `result.report_kind` is `comparison` or `extensions`. |
| GET | `/{job_id}/stream` | Server-Sent Events: a `progress` while planning ("Finding courses and quizzes…"), `start`, `progress` after every quiz and every finished step (`pct` counts partly finished courses), `enrich`, then `result` / `error` / `cancelled`. |
| GET | `/{job_id}/rows` | Audit rows as JSON (409 until the job succeeds). |
| GET | `/{job_id}/reconciliation` | The comparison that ran with the audit (404 if no report was stored). |
| POST | `/{job_id}/reconcile` | Compare a finished audit after the fact, against an uploaded file (`gold_standard_file`) or, if none is sent, the stored report. 409 for an extensions report. |
| GET | `/{job_id}/download` | Rows (and findings) as xlsx; for an extensions report, the "Extensions & attempts" sheet (409 until the job succeeds). |
| DELETE | `/{job_id}` | Request cancellation (409 if already finished). |

## Configuration

No tool-specific settings class; these come from `elearning_shared` or the environment:

| Env var | Use |
|---|---|
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Canvas REST connection (or the `_TEST`/`_BETA`/`_PROD` pair chosen by `CANVAS_ENV`). |
| `CANVAS_ACCOUNT_ID` | Account whose terms, courses and users are searched. |
| `CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD` | Browser login used to read New Quiz participant data: extra time (CAS comparison) and Moderate-page attempts (extensions report). Required whenever New Quizzes are checked for either. |
| `CANVAS_ADMIN_TOTP_SECRET` | Optional. Base32 authenticator secret, if that admin account has MFA. |
| `ACCOMMODATIONS_CONCURRENCY` | Optional. How many courses are audited at once (both reports and the split-test quiz list). Default 5; `1` runs one course at a time, as before 2026-11-13. Blank, non-numeric or below 1 falls back to 5. New Quiz logins stay one at a time regardless. |
| `ACCOMMODATIONS_AUDIT_DATA_PATH` | Optional. Folder for the stored report. Default: `$CETL_DATA_DIR/data/accommodations_audit`, or `data/accommodations_audit` when `CETL_DATA_DIR` is unset. |

Playwright's Chromium must be installed on the server for New Quiz extra
time to work.

## How it works

### CAS comparison (`orchestration.run_audit`)

1. **Decide the mode**: *report* (term only + stored report + no sweep),
   *user*, *course* (course or quiz given), or *term*. Keep only the CAS
   rows for the ticked types.
2. **Plan the work**, one plan per engine.
   - Report mode (`report_scope.build_report_plan`): list the term's
     courses (`GET /api/v1/accounts/:id/courses?enrollment_term_id=`), and
     keep those whose SIS ID tail (e.g. `PHL-212-OL-C` from
     `202610-PHL-212-OL-C`) is named in the report. Report courses not found
     become a warning.
   - Otherwise (`planner.AuditPlanner`): names are resolved first
     (`resolver.py`: term names against `GET /accounts/:id/terms`, courses
     via `GET /accounts/:id/courses?search_term=`, users via
     `GET /accounts/:id/users?search_term=`, quiz titles against the course's
     quiz list). Term → every course in the term; user →
     `GET /users/:id/enrollments` (active student enrollments); course/quiz
     → direct.
3. **Audit each step** for extra time and spell check, up to
   `ACCOMMODATIONS_CONCURRENCY` (5) courses at a time, and within a course
   `service.QUIZ_CONCURRENCY` (4) quizzes at a time
   (`service.AccommodationService`). Skipped when only split test is ticked.
   For each quiz in a course:
   - quizzes: `GET /api/v1/courses/:id/quizzes` (classic) or
     `GET /api/quiz/v1/courses/:id/quizzes` (New Quizzes);
   - submissions: `.../quizzes/:id/submissions` (classic) or
     `.../assignments/:id/submissions` (new): classic extra time;
   - New Quiz items: `GET /api/quiz/v1/courses/:id/quizzes/:id/items`:
     spell check on essay questions (read only when spell check is
     selected);
   - New Quiz extra time: the **New Quiz LTI service's**
     `/api/assignments/:lti_id/participants`. Getting there needs a Bearer
     token and the quiz's LTI ID, which only appear when a browser opens the
     quiz. `LtiBrowser` logs in once per run (with MFA if needed). It visits
     only quizzes whose LTI ID isn't already cached; IDs are cached for good
     in the shared cache. If a quiz can't be read, the run continues and a
     warning is added.
   - **Participant user IDs are New Quiz numbers, not Canvas user IDs**
     (live: participant 6507 was Canvas user 14091). Before any row is
     built, `service._resolve_participant_users` translates each one: by
     session (the Canvas submission's `external_tool_url` names the
     participant's latest session; exact, once the student has opened the
     quiz; every session of the participant is tried, one per attempt), else
     by `full_name` against the course roster
     (`GET /courses/:id/enrollments?type[]=StudentEnrollment`, read once per
     course per run), only when exactly one unmatched student has that name.
     Participants matched neither way are left out, with a warning when only
     some of a quiz's participants fail, and always when a participant left
     out has extra time or attempts (the warning also says if the course
     roster came back empty).
4. **Split tests** (`split_tests.py`), when ticked: for each audited course,
   `GET /api/v1/courses/:id/assignments?include[]=overrides` lists every
   graded quiz (both engines) with its overrides. A quiz assigned to exactly
   one student gets that student's SIS ID (`GET /users/:id/profile`,
   cached). The list is kept in the job result as `quiz_catalog`.
5. **Enrich** (`enrichment.Enricher`): term names
   (`GET /accounts/:id/terms`) and student names/SIS IDs
   (`GET /users/:id/profile`) are filled in.
6. **Filter** out Canvas test-student rows (no SIS user ID).
7. **Compare** with the stored report, if any (`report_scope.build_comparison`
   → `reconciliation.reconcile`). The report is first narrowed to what the
   audit could have seen (its courses, or its students for a user search;
   the searched users count even when they produced no rows), then joined
   on SIS user ID + course key with exact matching only. Split-test rows are
   matched against the course's quiz titles instead.
8. The job result holds `report_kind: "comparison"`, `rows`, `metrics`,
   `warnings`, `scope_mode`, `course_given`, `types`, `quiz_catalog`,
   `searched_student_ids` and `reconciliation`.

### Extensions & attempts (`orchestration.run_extensions_report`)

1. Plan with the same `AuditPlanner` (same scope rules).
2. For each step (up to `ACCOMMODATIONS_CONCURRENCY` at a time): run the service's extra-attempt evaluator and keep
   students with `extra_attempts > 0`. Classic reads quiz submissions; New
   reads LTI participants (through `LtiParticipantProvider`, as for extra
   time) plus any submission with no participant, taking the larger value.
   Once per course, read `GET /api/v1/courses/:id/assignments?include[]=overrides&override_assignment_dates=false`
   (without that flag Canvas reports override dates as the quiz's own dates,
   which hid most extensions); each student override at least a minute
   later than the student's usual dates becomes a date-extension row
   (`extensions.extension_rows`). The usual dates are those of the
   section (or course-wide) overrides that reach the student, the most
   lenient if several do, else the quiz's everyone-dates
   (`extensions.usual_dates`). When a course has a quiz with dates per
   section, its student enrollments are read once
   (`repo.list_student_sections`, the same call that gives the roster) to
   find each student's sections. A date an override leaves out is the
   student keeping the quiz's own date.
3. Enrich and filter test students as above. The browser is closed at the
   end, even on failure. No CAS report.
   A Canvas error on one step (a course's submissions or assignments
   can't be read, after retries) skips that step with a "Skipped …"
   warning instead of failing the report.
4. The job result holds `report_kind: "extensions"`, `rows`, `metrics`,
   `warnings` (LTI problems, as in the audit, plus skipped courses) and
   `reconciliation: null`.

Terms, courses, quizzes and users are cached in the shared SQLite cache
(TTLs from `CANVAS_TTLS`, except quiz lists, kept an hour). Single courses
are under the shared `courses` namespace; a term's course list is under
`accommodations_audit:term_courses`. Submissions, participants, items,
enrollments and assignment overrides are always read live.

## Files

- `routes.py` — FastAPI router; also the xlsx writer (`_write_xlsx_to_buffer`).
- `schemas.py` — HTTP request/response models.
- `orchestration.py` — `run_audit`, the CAS comparison pipeline (mode → plan → audit → split-test quiz lists → enrich → filter → compare), and `run_extensions_report`.
- `split_tests.py` — finds a student's split-test quiz copies from a course's quiz list.
- `extensions.py` — turns quiz overrides into date-extension rows, comparing each student's dates with their section's or everyone's.
- `planner.py` — turns a scope into audit steps (`AuditScope`, `AuditStep`, `AuditPlanner`).
- `resolver.py` — turns typed names into Canvas terms/courses/quizzes/users.
- `service.py` — loads one quiz's data and builds audit rows; one evaluator per engine/type.
- `enrichment.py` — adds term names and student names/SIS IDs to rows.
- `gold_standard.py` — parses the CAS report; maps its labels to accommodation types ("Tests Divided for Separate Days" → split test).
- `reconciliation.py` — joins report records with audit rows into findings.
- `report_scope.py` — report-scoped planning, and narrowing the report before comparing.
- `report_store.py` — saves/loads the uploaded report on disk.
- `repos/base.py` — `AccommodationRepo` protocol and `AccommodationType`.
- `repos/canvas_repo.py` — live Canvas implementation (with caching).
- `repos/json_repo.py` — reads the sample dumps in `dumps/`; used by tests.
- `models/canvas.py`, `models/audit.py`, `models/parsing.py` — domain models (including `QuizAssignment` / `StudentOverride` from the Assignments API) and parsing helpers.
- `lti_participants.py` — `LtiParticipantProvider`: one token and one `NewQuizClient` per course for a whole run.
- `new_quiz_client.py` — HTTP client for the New Quiz LTI service (401 → refresh token once).
- `lti_browser.py` — the long-lived logged-in Playwright browser.
- `session.py` — Canvas backdoor login, MFA, and token/LTI-ID extraction from a quiz page.
- `lti_id_cache.py` — permanent Canvas-ID → LTI-ID cache.
- `dumps/` — sample Canvas responses for tests.
- Frontend: `frontend/src/tools/accommodations_audit/` — `AuditPage` (the two-mode switch), `AuditForm` (both modes), `ReportPanel`, `ProgressView`, `ResultsTable`, `ReconciliationPanel`, `ExtensionsTable`, hooks `useAudit` (takes the start path), `useReport`, `useReconciliation`.
- Route tests: `tests/api/test_accommodations_audit_routes.py`, `tests/api/test_accommodations_audit_report_routes.py`.

## Testing

From the repo root:

    .\.venv\Scripts\python.exe -m pytest tools/accommodations_audit tests/api/test_accommodations_audit_routes.py tests/api/test_accommodations_audit_report_routes.py -m "not integration" -q -p no:cacheprovider

Frontend, from `frontend/`:

    npx vitest run src/tools/accommodations_audit

Unit tests use the JSON dumps, in-memory fakes and `httpx.MockTransport`;
no test touches Canvas or launches a browser.
`tests/integration/test_canvas_repo.py` hits real Canvas and is opt-in
(`-m integration`).

## Fixed recently

- **2026-11-24 — The extensions report missed most date extensions.**
  Unless asked not to, Canvas's Assignments API replaces a quiz's own dates
  with dates taken from its overrides. Each student's override was
  therefore compared with another override's date, looked the same as
  "everyone's", and was dropped (a test course showed 3 extensions out of
  24). The report now asks for `override_assignment_dates=false`. **Extensions
  reports run before this date are incomplete; run them again.** Also fixed
  at the same time: a date an override leaves out now means the student
  keeps everyone's date (it used to read as "no deadline"), and differences
  under a minute (Canvas's 11:59:00 vs 11:59:59) no longer count as an
  extension.
- **2026-11-25 — The progress bar barely moved, in both reports.** It
  advanced only when a whole course finished, so a one-course search went
  from 0% to 100% at the end. It now moves after every quiz, names the
  course and quiz count, and says "Finding courses and quizzes…" while the
  courses are looked up.
- **2026-12-01 — Quizzes with dates set per section.** A quiz assigned to
  sections rather than to Everyone had none of its date extensions
  reported, and on a quiz assigned to Everyone a student's override was
  compared with everyone's dates rather than their section's, so a section
  with later dates could look like an extension. Each student's override is
  now compared with their own section's dates. Extensions reports on
  multi-section courses run before this date may be incomplete or list
  sections' normal dates as extensions.
- **2026-12-03 — The extensions report dropped or failed on some New
  Quizzes.**
  - It read every New Quiz's questions although only spell check uses them,
    and an error there failed the whole job. Questions are now read only
    for spell check, and in the extensions report a Canvas error on one
    course skips that course with a warning.
  - A student who used more than one attempt was matched to Canvas only by
    their first New Quiz session, while Canvas names the latest. Every
    session is now tried, so they no longer fall back to name matching
    (and get dropped when the name isn't unique).
  - If no participant on a quiz could be matched, Moderate-page attempts
    vanished without a message. Now there is always a warning when a
    participant left out has extra time or attempts.
- **2026-12-03 — A search for a student on one quiz covered the whole
  course.** With both a user and a quiz filled in, both reports audited
  every quiz in the course (logging in to each New Quiz) and the
  extensions report listed the student's date extensions on all of them.
  A search whose name matched several students dropped the quiz as well.
  Now only the named quiz is audited and reported.
- **2026-12-03 — A one-quiz search lost the course details.** The quiz
  was audited without its course, so its rows had no course name, code,
  SIS ID or term, and the CAS audit, which matches approvals on the SIS
  course ID, listed every approval in that course as missing. The course
  is now fetched for a quiz search too. **One-quiz CAS audits run before
  this date showed false "missing" findings.**
- **2026-12-03 — A course name without a term failed after the job
  started.** The form suggested "CHM-115" works on its own, but a course
  name is only searched within a term, so the job started and then failed.
  The form and the API now refuse it straight away and ask for the term
  (or the course's Canvas ID).
- **2026-12-03 — Three caching and lookup bugs in the CAS audit.**
  - A term's course list and a single course were cached under the same
    key, so a term ID equal to a course ID read the wrong entry and failed.
    Term lists now have their own namespace (old ones are ignored).
  - Quiz lists were cached for a day, so a quiz made today was skipped
    until tomorrow. They're now kept an hour.
  - A course audited without its course details tried a lookup that could
    never succeed and fell back to a blank course; it now looks the course
    up by ID.

## Known limitations / TODO

- **Extensions report, group dates:** a quiz with dates set for a student
  group is compared with everyone's dates, not the group's. Group-dated
  quizzes are rare here; the other open bugs are listed in `ROADMAP.md`,
  "Accommodations Audit fixes".
- CAS doesn't approve extra attempts or date extensions, so they aren't in
  the comparison; they're the stand-alone extensions report.
- Split-test matching depends on the copy's title or on it being assigned
  to the student alone. A copy titled some other way **and** assigned to a
  section shows up as **missing**. Copies a student was given in a different
  course aren't looked for. Split-test copies without a CAS approval aren't
  flagged.
- Classic practice quizzes and ungraded surveys have no Canvas assignment,
  so they're missing from the Assignments API, which is where date
  extensions and split-test copies are read. Extra time and extra attempts
  on them **are** checked (those come from the quiz list). What's missed:
  a date extension on one isn't in the extensions report, and a split-test
  copy made as a practice quiz isn't found (the approval shows as
  missing). Graded quizzes, graded surveys and all New Quizzes are fully
  covered. Reading those quizzes' overrides from
  `/quizzes/:id/assignment_overrides` would close the gap, at one call per
  such quiz.
- New Quiz attempts need the browser login. Without it (or if it fails)
  only the Canvas submission's `extra_attempts` is read, and a warning says so.
- A New Quiz participant who hasn't opened the quiz is matched to Canvas by
  name. Two students with the same name in one course, or a name that
  differs between New Quizzes and Canvas, leaves that participant out (with
  a warning).
- Finding a quiz's LTI ID depends on the quiz page loading the New Quiz
  service. For some Respondus LockDown quizzes the page sometimes stops at
  the launch step, so that quiz is skipped with a warning; a re-run usually
  gets it (the ID is cached once found).
- Courses run `ACCOMMODATIONS_CONCURRENCY` (5) at a time and quizzes within
  a course 4 at a time, but each New Quiz not yet in the LTI ID cache needs
  its own page visit in the one shared browser, one at a time. A term's
  first run is the slowest; later runs reuse the cached IDs.
- Any error from the New Quiz service (login, token, missing LTI ID, or an
  HTTP error after retries) skips that quiz with a warning. An error from the
  Canvas REST API itself skips that course with a warning in the extensions
  report, but still fails the whole CAS audit after retries (a skipped course
  would show every approval in it as missing).
- The New Quiz LTI host (`example.quiz-lti-pdx-prod.instructure.com`) is
  hard-coded.
- Spell check can only be checked per quiz, not per student (a Canvas
  limitation).
- Matching is exact on course key (`SUBJECT-NUMBER-MODALITY-SECTION`).
  Cross-listed or renamed sections show up as `ambiguous_course` or
  `course_not_in_scope`.
