# CETL Dashboard — Roadmap

Everything that is unfinished, planned, or waiting on a decision, in one
place. Maintained by hand: when something ships, delete it here and update the
README it belongs to. Each tool's own "Known limitations" section (linked at
the bottom) is the detailed backlog for that tool; this file lists only the
items that matter to the dashboard as a whole, plus an index to those sections.
For how the project got here, see `docs/HISTORY.md`.

## Where things stand (2026-11-13)

- **20 tools in the dashboard**, each with a backend router, a frontend page,
  tests and a README. The original migration of about 20 standalone tools is
  finished; Upload Blank Submissions and GK Student Activity were added
  afterwards.
- **Tested.** About 2,700 backend and 700 frontend tests pass against fake
  Canvas data, and every tool has been run from the dashboard against live
  Canvas.
- **On the server.** The dashboard is installed on a Windows Server VM
  (IIS + Windows Authentication), with access through an AD security group.
- **No automatic testing.** There is no GitLab pipeline (decided 2026-10-23: not
  worth a runner for a project this size). Tests are run by hand before merging.

## Now

Blocking or risky. Most important first.

- [ ] **Schedule the weekly restart.** Finished jobs stay in memory until the
      service restarts (see "Finished jobs are never pruned" below). Add a
      scheduled task on the server that runs `Restart-Service cetl-dashboard`
      early Sunday morning (`DEPLOYMENT.md`, "Memory").
- [ ] **Run Accommodations Audit on a whole term.** The fix for the
      extensions report missing most date extensions is merged (2026-11-24),
      and the progress bar now moves quiz by quiz. It audits 5 courses at a
      time (`ACCOMMODATIONS_CONCURRENCY`) and skips a New Quiz on any New Quiz
      service error instead of failing. Run a term sweep and the extensions
      report on live Canvas; if Canvas throttles or the New Quiz login
      misbehaves, set `ACCOMMODATIONS_CONCURRENCY=1` in `.env` and restart.
      The open bugs below still apply; in particular, extensions on quizzes
      with dates set per section are missed.

## Accommodations Audit fixes

Found in a code review on 2026-11-18. The extensions & attempts report is
the one misbehaving, so it comes first.

**Fixed so far** (details in the tool README, "Fixed recently"):

- 2026-11-24: the extensions report compared each student's override with
  override dates instead of the quiz's own dates, which hid most extensions
  (3 of 24 found on a test course). Runs before this date are incomplete.
  Also fixed: a date an override leaves out now counts as everyone's, and
  differences under a minute are ignored.
- 2026-11-25: the progress bar in both reports moved only when a whole
  course finished; it now moves per quiz.

None of the open items below has been reproduced on live Canvas yet. Check
one live response before fixing the item under "Check on live Canvas first"
at the end.

### Extensions & attempts report: bugs

- [ ] **Extensions on quizzes assigned by section are missed, or wrongly
      reported.** When a quiz isn't assigned to Everyone
      (`only_visible_to_overrides`), `compare_to_everyone` returns nothing,
      so no extension on that quiz is ever reported. The rule exists to skip
      split-test copies, but it also skips every multi-section course with
      dates set per section. When the quiz *is* assigned to Everyone, a
      student's override is compared with Everyone's dates, not with their
      own section's. A student whose section simply has later dates then
      shows as extended. Fix: compare against the dates the student would
      otherwise get (their section's override, else Everyone's). Skip only
      quizzes whose overrides all name individual students.
- [ ] **A user + quiz search ignores the quiz.** `planner._build_from_ids`
      makes a USER step that still carries `quiz_id`. `_execute_step` audits
      the whole course for a USER step, and `_report_step` filters
      extensions by quiz only for QUIZ steps. A search for one student on one
      quiz returns every quiz in the course, and for New Quizzes it logs in
      to every one. The CAS audit has the same problem.
- [ ] **One bad New Quiz can fail the whole report.**
      `_load_quiz_audit_context` (`service.py`) fetches every New Quiz's
      questions (`list_items`), but only spell check uses them. In this
      report that is one wasted call per quiz. Worse, an HTTP error from that
      call is a Canvas error, not a New Quiz service error, so it fails the
      job instead of skipping the quiz. Fetch questions only when spell check
      is selected. More generally, a Canvas error on one course's
      assignments or submissions fails the whole run. A term-wide report
      should skip that course with a warning.
- [ ] **Students who used extra attempts often aren't matched by
      session.** `Participant.from_api` keeps only a participant's *first*
      session, but the Canvas submission links to the latest one. A student
      with more than one attempt (exactly who this report is about) then
      falls back to matching by name, and is dropped if the name isn't
      unique in the course. Match on any of the participant's sessions.
- [ ] **No warning when no participant on a quiz matches.**
      `_resolve_participant_users` warns only when *some* participants
      matched. If none match (the roster read came back empty, or New
      Quizzes formats names differently), every Moderate-page attempt on
      that quiz disappears with no message. Warn when the course roster
      isn't empty and the quiz is assigned to Everyone.
- [ ] **A single-quiz search loses the course details.** A QUIZ step has no
      `course`, so `audit_quiz` uses a blank placeholder. Attempt rows come
      back without course name, code, SIS ID or term, while date-extension
      rows in the same report have them. In the CAS audit it's worse:
      `reconciliation.py` matches rows on the SIS course ID, so a
      single-quiz audit reports every CAS approval for that course as
      missing. Fetch the course when planning a quiz step.

### Extensions & attempts report: gaps to decide on

- A time extension added through Classic "Moderate this quiz" to an attempt
  in progress (a later end time) isn't read.
- An override can still name a student who has since dropped, and that
  student appears in the report. Decide whether to keep only active
  enrollments.

### CAS audit and shared code: bugs

- [ ] **A course name without a term fails after the job starts.** The form
      suggests `"CHM-115"` on its own works, but the planner raises
      "course_query requires term_id" once the job is already running.
      Either reject it in `_validate_scope` and in `AuditForm.jsx`, or search
      every term.
- [ ] **The course lookup fallback can never succeed.** `audit_course`
      falls back to `repo.get_course(term_id=0, …)`, which turns down every
      course (none is in term 0), after a live call. Use `get_course_by_id`.
- [ ] **Course lists and single courses share cache keys.**
      `CanvasRepo.list_courses` caches a term's course list under
      `("courses", term_id)`, and `get_course` / `get_course_by_id` cache a
      single course under `("courses", course_id)`. When a term ID equals a
      course ID, one reads the other's data and fails. Use separate
      namespaces or prefixed keys.
- [ ] **New quizzes are missed for up to a day.** Quiz lists are cached for
      a day, so a quiz created today isn't audited (and gets no attempts
      rows) until tomorrow. Use a shorter TTL, or read live for a
      single-course search.

### Optimizations

- [ ] **Ask Canvas for 100 items per page.** `CanvasClient.paginate` adds no
      `per_page`, and only `list_course_students` and
      `list_quiz_assignments` pass one. Quiz lists, submissions, New Quiz
      questions, term course lists, enrollments and searches come back 10 at
      a time, so a 40-student quiz takes 4 submission requests instead of 1.
      Fix it in `canvas_repo.py`, or as a default in `CanvasClient.paginate`,
      which would speed up every tool.
- [ ] **A user search audits the whole class.** A USER step evaluates every
      student on every quiz in the course and then keeps one student's rows.
      Where Canvas allows it, fetch only that student's submission.
- [ ] **Quizzes within a course run one at a time** (`audit_course`). Run
      them concurrently under the existing limits. The comment above
      `DEFAULT_STEP_CONCURRENCY` in `orchestration.py` says this already
      happens; it doesn't.
- [ ] **Run lookups in parallel.** `_courses_from_steps`,
      `_searched_student_sis_ids` and the per-quiz profile lookups in
      `_build_quiz_catalog` await one at a time; run each set together.
- [ ] **Keep the concurrency limit in one place.** Steps are limited to 5 by
      `_run_bounded`, and then again to 20 by `svc._semaphore` inside
      `_execute_step`. The inner limit never applies; remove it.

### Check on live Canvas first

- New Quiz participant extra time: the participant payload has
  `extra_time_enabled`, `extra_time_in_seconds` and related fields both at
  the top level and under `enrollment`, and the code reads only
  `enrollment`. Give one student extra time on the Moderate page and see
  which set changes.

## Next

Dashboard-wide improvements, roughly in priority order.

- [ ] **No audit trail of who ran what.** The backend logs record what a tool
      did, not who started it. IIS sign-in is now in front of the dashboard and
      its logs record the user; passing that identity through to the backend
      log line would close the gap.
- [ ] **Finished jobs are never pruned.** Results, progress and download
      links live in the backend's memory until it restarts, and a restart loses
      running jobs and undownloaded results. The weekly restart is the
      workaround. Options: evict results after N hours, or persist results to
      the data folder so a restart keeps them.
- [ ] **No monitoring.** Nothing alerts anyone if the service stops, and
      backups depend on the VM's own backups (`DEPLOYMENT.md`, "Before you
      start").
- [ ] **Package `elearning_shared`** (`pyproject.toml` metadata and
      `pip install -e .`) so the backend no longer needs `PYTHONPATH=shared`.
- [ ] **Lint, format and type-check.** Ruff and Pyright were planned and never
      set up; `pyproject.toml` has a placeholder. Match surrounding style until
      then.
- [ ] **Promote the backdoor login** (`tools/accommodations_audit/session.py`)
      into `elearning_shared.web_login`. It now has three consumers, and
      `web_login` importing it lazily is the one place the shared package
      reaches into `tools/`.
- [ ] **Cancel can't stop thread work.** Tools that run a sync pipeline in a
      worker thread (Gradebook Export, Teacher Activity Report, PDF to DOCX,
      Course Content Downloader's zipping) keep working after Abort until the
      current item finishes. A cancel flag passed into the sync service would fix
      the first two.
- [ ] **Temp archives leak without `CETL_DATA_DIR`.** Course Content Downloader
      and Gradebook Export archives that are never downloaded are only cleaned up
      at startup when `CETL_DATA_DIR` is set; otherwise they sit in the system
      temp folder.
- [ ] **Course Content Downloader reads `ZIP_PASSWORD` from `.env`.** Output
      passwords belong on the form (as Gradebook Export does); move it the next
      time that tool is touched.
- [ ] **Real progress percentages** for GK Student Activity and Online Student
      Activity (the bar is decorative until the run completes), and show live
      `warning` events while a run is in progress (Online Student Activity, MS
      LTI Report).
- [ ] **Per-tool Canvas token override** (`CANVAS_TOKEN_<TOOL_NAME>` plus a
      tool-local `get_canvas`): designed, not implemented, no tool has needed it.
      Build it only when one does.

## Later and ideas

Features that have been asked about or would clearly help, not yet scheduled.

- **GK Student Activity:** flag students who opened the course once and then
  stopped (a cutoff date compared against `last_activity_at`); get parent
  contacts from a Slate family export in the datalake instead of a manual upload.
- **Canvas String Search:** search module links' `external_url`, not only the
  title; fetch `/modules/:id/items` for modules Canvas truncates; one fetch per
  course in library mode; search quiz questions, rubrics, syllabus and files.
- **Canvas Tab Auditor:** filter with Canvas's `enrollment_term_id` instead of
  listing the whole account; distinguish hidden tabs from visible ones.
- **Accommodations Audit:** re-try skipped New Quizzes once at the end of a run
  instead of asking for a re-run; make the New Quiz LTI host configurable.
  (Fixes and speed-ups are in "Accommodations Audit fixes" above.)
- **MS LTI Report:** include Canvas course id and name in rows (courses without
  an SIS ID are unidentifiable); list failed courses on the page and in Excel.
- **Portfolio Copy:** check for an existing review copy before copying (a
  second run makes duplicates); include the new course's name and code in rows.
- **Portfolio Provisioning:** make the dry run detect an existing `P-<login>`;
  add a confirmation before a live run; process batch rows concurrently.
- **Delete Inactive Enrollments:** keep the rollback CSV when a live run is
  aborted part-way; put skipped enrollments in a download.
- **LPI Management:** cache instructor lookups between runs.
- **PDF to DOCX:** upload size cap or move to the job/SSE pattern;
  password-protected PDFs; OCR for scanned PDFs.
- **Publish Courses:** a form field for `online_sis_pattern`.
- **ReadyGo Feed:** skip or flag courses with no SIS ID; wire `ToolConfig` in as
  the `GET /config` response model.
- **Respondus Settings Audit:** skip a bad term with a warning instead of
  failing the job; filter courses by workflow state.
- **Teacher Activity Report:** either support beta or remove the dead beta
  branch; cache teacher and course lookups.
- **Users Without SIS ID:** stream the account's users instead of loading them
  all first; mark unverified users in the results and Excel.

## Questions for someone with institutional knowledge

These can't be settled from the code. Each is also noted in the tool's README.

- **Accommodations Audit:** the label mapping in `gold_standard.py` was built
  from the one official CAS report CETL has (split test = "Tests Divided for
  Separate Days"). When CAS sends a new report, run it through the tool and
  check that every approval it lists for extra time, split tests and spell
  check shows up in the comparison; a label written a new way would be
  silently skipped. (Extra attempts and date extensions are never in the CAS
  report; they're the separate Extensions & attempts report.)
- **Delete Inactive Enrollments:** the original README listed summer sub-term
  keys that don't exist in `term_config.py`; the code was kept as the source of
  truth. Also, the `-GA` / `-OL-2` exclusions are substring matches, so a
  prefixed SIS ID such as `202650GA-…` lands in the main run; confirm the
  registrar's SIS-ID conventions.
- **Canvas Tab Auditor:** hidden tabs count as "Yes". Decide whether "Yes"
  should mean "visible to students".

## Per-tool backlogs

The detailed list for each tool is the last section of its README.

| Tool | Backlog |
| --- | --- |
| Accommodations Audit | [Known limitations / TODO](tools/accommodations_audit/README.md#known-limitations--todo) |
| Canvas String Search | [Known limitations / TODO](tools/canvas_string_search/README.md#known-limitations--todo) |
| Canvas Tab Auditor | [Known limitations / TODO](tools/canvas_tab_auditor/README.md#known-limitations--todo) |
| Course Content Downloader | [Known limitations / TODO](tools/download_course_content/README.md#known-limitations--todo) |
| Delete Inactive Enrollments | [Known limitations / TODO](tools/delete_inactive/README.md#known-limitations--todo) |
| GK Student Activity | [Known limitations / TODO](tools/gk_student_activity/README.md#known-limitations--todo) |
| Gradebook Export | [Known limitations / TODO](tools/gradebook_export/README.md#known-limitations--todo) |
| LPI Management | [Known limitations / TODO](tools/lpi_management/README.md#known-limitations--todo) |
| MS LTI Report | [Known limitations / TODO](tools/ms_lti_report/README.md#known-limitations--todo) |
| Online Student Activity | [Known limitations / TODO](tools/ol_student_activity/README.md#known-limitations--todo) |
| PDF to DOCX | [Known limitations / TODO](tools/pdf_to_docx/README.md#known-limitations--todo) |
| Portfolio Copy | [Known limitations / TODO](tools/portfolio_copy/README.md#known-limitations--todo) |
| Portfolio Provisioning | [Known limitations / TODO](tools/portfolio_provisioning/README.md#known-limitations--todo) |
| Publish Courses | [Known limitations / TODO](tools/publish_courses/README.md#known-limitations--todo) |
| ReadyGo Feed | [Known limitations / TODO](tools/readygo_feed/README.md#known-limitations--todo) |
| Respondus Settings Audit | [Known limitations / TODO](tools/respondus_settings/README.md#known-limitations--todo) |
| Teacher Activity Report | [Known limitations / TODO](tools/teacher_activity_report/README.md#known-limitations--todo) |
| TII Clarity Courses | [Known limitations / TODO](tools/tii_clarity_courses/README.md#known-limitations--todo) |
| Upload Blank Submissions | [Known limitations / TODO](tools/upload_blanks/README.md#known-limitations--todo) |
| Users Without SIS ID | [Known limitations / TODO](tools/users_without_sis_id/README.md#known-limitations--todo) |

## How to keep this file useful

- A new tool gets a row in the table above, and a line in "Where things
  stand" only if it changes the count.
- A finished item is deleted, not ticked. The tick boxes are for the
  continuity checklist, which is re-checked rather than completed.
- Put a tool-specific limitation in the tool's README first; add it here only
  when it affects more than one tool or needs someone outside the code to decide.
