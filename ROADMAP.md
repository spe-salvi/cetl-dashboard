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
  finished; GK Student Activity was added afterwards.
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
- [ ] **Run Accommodations Audit on a whole term.** Every bug from the
      2026-11-18 review is fixed (see "Accommodations Audit fixes"), but
      none of the fixes has been tried on live Canvas yet: quizzes with
      dates set per section, New Quiz students with several attempts, and
      the 2026-12-03 speed-ups. It now audits 5 courses at a time
      (`ACCOMMODATIONS_CONCURRENCY`) and 4 quizzes at a time within each
      course (`QUIZ_CONCURRENCY` in `service.py`), so up to 20 quizzes are
      in flight. Run a term sweep and the extensions report on live Canvas;
      if Canvas throttles or the New Quiz login misbehaves, set
      `ACCOMMODATIONS_CONCURRENCY=1` in `.env` and restart, or lower
      `QUIZ_CONCURRENCY`.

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
- 2026-12-01: quizzes with dates set per section. Their extensions were
  missed (quiz not assigned to Everyone) or compared with everyone's dates
  instead of the student's section's. Now compared with the section's.
- 2026-12-03: New Quiz questions are read only for spell check, and a
  Canvas error on one course skips it with a warning in the extensions
  report; participants are matched on every session, not just the first;
  a warning appears whenever a participant who can't be matched has extra
  time or attempts.
- 2026-12-03: a search for one student on one quiz audited the whole
  course (in both reports); it now covers just that quiz.
- 2026-12-03: a one-quiz search lost the course's name, SIS ID and term,
  so the CAS audit listed every approval in the course as missing.
- 2026-12-03: a course name without a term is refused by the form and
  the API instead of failing after the job starts.
- 2026-12-03: the remaining CAS bugs: term course lists no longer share
  cache keys with single courses, quiz lists are cached an hour instead of
  a day, and the course lookup fallback uses the course ID.

Every bug from the review is now fixed. What's left are two decisions and
one live check: look at one live response before changing anything under
"Check on live Canvas first" at the end.

### Extensions & attempts report: gaps to decide on

- A time extension added through Classic "Moderate this quiz" to an attempt
  in progress (a later end time) isn't read.
- An override can still name a student who has since dropped, and that
  student appears in the report. Decide whether to keep only active
  enrollments.

### Optimizations

Done 2026-12-03: Canvas list calls ask for 100 items a page (in
`CanvasClient.paginate`, so every tool gets it); quizzes within a course
run 4 at a time, sharing one roster read; course and profile lookups run
together; and the step limit lives only in `_run_bounded`.

- **Not done: a user search still reads the whole class.** Canvas has no
  per-student filter on quiz submissions or New Quiz participants, so the
  calls are per quiz either way (one page each now), and other students'
  rows are dropped before any per-student lookups. Nothing worth saving.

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
- **Teacher Activity Report:** cache teacher and course lookups.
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
| Catechism Assessment | [Known limitations / TODO](tools/catechism_assessment/README.md#known-limitations--todo) |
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
| Users Without SIS ID | [Known limitations / TODO](tools/users_without_sis_id/README.md#known-limitations--todo) |

## How to keep this file useful

- A new tool gets a row in the table above, and a line in "Where things
  stand" only if it changes the count.
- A finished item is deleted, not ticked. The tick boxes are for the
  continuity checklist, which is re-checked rather than completed.
- Put a tool-specific limitation in the tool's README first; add it here only
  when it affects more than one tool or needs someone outside the code to decide.
