# Catechism Assessment

The Catechism (CCC) Assessment exams are the two exams THE-101, THE-110 and
THE-115 students take each semester. This tool does CETL's "Catechism
Assessment Update" Scribe guide for one Canvas term, in two parts:

- **Review** checks everything and changes nothing.
- **Update** makes the changes in Canvas: it prepares a plan, you look it
  over (and change any section's blueprint), then one click applies it.

Both take the same eight dates: when Exam 1 and Exam 2 open and close, once
for Main campus & online and once for Gaming, Austria, whose dates differ.
GK dual-enrollment sections don't take the exams and are skipped.

What is checked (Review) and done (Update):

- **Blueprints** (Scribe steps 1-18). Exam 1 and Exam 2 there once each,
  published, locked, on the dates entered for the blueprint's campus. The
  Catechism Assessment module right after Week 2 (only blueprints with weekly
  modules, the THE-110 online ones). Synced. Associated with this term's
  sections only.
- **Sections** (Scribe steps 19-44). Associated with the right blueprint.
  One copy of each exam (the blueprint's, with the lock icon) on the entered
  dates. One Catechism Assessment Information page. No empty "Assignments" or
  "CCC Assessments" groups, no empty Catechism Assessment modules. The module
  right after Week 2 (or Module 2).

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

4. Open <http://localhost:5173/catechism_assessment>.

**First run.** Review and Prepare only read. Fall 2026 (term 121) took about
a minute for 9 blueprints and 53 sections. A Prepare for Spring 2027 (term
122) matched all 41 sections to a blueprint with no choices left to make.
**Apply writes to Canvas**: the first time, run it for one course (tick only
THE-101, say) and check the result with a review.

Without the frontend, <http://localhost:8000/docs> lists the endpoints under
`catechism_assessment`. A 503 error names a setting missing from `.env`.

## Using it

### Review

1. Pick the **term** the exams are for.
2. Enter when each exam **opens** and **closes**, for **Main campus & online**
   and for **Gaming, Austria**. An exam opens at 12:00 AM on its open date and
   is due and closes at 11:59 PM on its close date, Eastern time. Click
   **Run review**.
3. The **Blueprints** table lists each Catechism blueprint with its exam
   dates, sync state and issues; Gaming ones are tagged. "Not used this term"
   means no section in the term is associated with it (last semester's online
   blueprint, for example); its dates aren't checked while other blueprints are
   in use.
4. The **Sections** table lists every THE-101/110/115 section, showing only
   those with issues until you clear the box. "Module follows" is the module
   just before the Catechism Assessment module.
5. **Download Excel** gives both tables as two sheets, with links to each course.

### Update

1. Switch to the **Update** tab (the term and dates you entered carry over).
   Untick any course you want to leave out of this run (e.g. THE-110), and
   click **Prepare update**. Nothing changes in Canvas yet.
2. The plan lists, for each blueprint that gets sections: the exam dates it
   will be given, exams to lock, a module move, the courses from other terms
   to remove, the sections to add, and the sync. Below, every section with a
   **Blueprint** dropdown, already set where the rules are clear (see "Which
   blueprint" below), and its current issues. Change a dropdown to move a
   section, or set it to "Don't update" to leave it alone; the blueprint list
   follows.
3. Click **Apply update**. The progress card follows the four phases; the
   syncs take a few minutes.
4. The outcome lists every change with ✓ or ✕ (and Canvas's error), and, per
   section, anything to look at by hand. Run a review with the same dates to
   confirm.

A plan can be applied once, within an hour of preparing it (after that,
prepare again: the sections may have changed).

### Trying it on Beta or Test

The **Canvas** buttons at the top of the form (Live / Beta / Test) choose
which Canvas a Review or Prepare reads. Apply always runs on the Canvas
its plan was prepared on, so a plan made on Beta can't change Live. The
results, plan and outcome say "Canvas Beta (…), not live" when they aren't
from Live, the buttons read "Run review on Beta", "Prepare update on Beta"
and "Apply update on Beta", and the Excel file is named
`catechism_assessment_beta_….xlsx`.

Beta and Test are copies of Live from their last refresh (Beta weekly, Test
every few weeks), with the same course and term ids. Courses, sections and
associations made in Live since then aren't there, and the refresh wipes
whatever a run changed. A button is greyed out ("Not configured") when its
instance can't be worked out (see Configuration).

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/catechism_assessment/instances` | The Canvas instances a run can use: `[{key, label, host, configured}]` for live, beta and test (no tokens). |
| `POST` | `/api/catechism_assessment` | Start a review. Body below, with an optional `"instance": "live" \| "beta" \| "test"` (default live; 422 if that instance isn't configured). Returns `{"job_id"}` (202); 422 for a missing date, an exam closing before it opens, or Exam 2 opening before Exam 1 closes. |
| `POST` | `/api/catechism_assessment/plan` | Prepare an update: the review body plus `"courses": ["101", "110", "115"]` (default all; at least one). |
| `POST` | `/api/catechism_assessment/apply` | Apply a plan, on the plan's instance: `{"plan_job_id", "choices": {"<section id>": <blueprint id> or null}}`; sections left out keep the plan's choice. 409 for a plan that isn't finished, is over an hour old or was already applied; 422 for a blueprint that isn't one of the section's options. |
| `DELETE` | `/api/catechism_assessment/{job_id}` | Cancel a running review or Prepare. |
| `GET` | `/api/catechism_assessment/{job_id}` | Status and stats; tables are collapsed to `blueprints_count` / `sections_count`. |
| `GET` | `/api/catechism_assessment/{job_id}/stream` | Server-Sent Events: `start`, `progress`, `warning`, then `result` / `error` / `cancelled`. |
| `GET` | `/api/catechism_assessment/{job_id}/rows` | A review's `{term, instance, dates, blueprints, sections}` (409 before it succeeded). |
| `GET` | `/api/catechism_assessment/{job_id}/download` | A review's Excel report (Blueprints and Sections sheets). |
| `GET` | `/api/catechism_assessment/{job_id}/plan` | A prepared plan: `{instance, term, dates, courses, blueprints, sections, stats}`. |
| `GET` | `/api/catechism_assessment/{job_id}/outcome` | What Apply did: `{instance, term, blueprints, sections, stats}`, each with its `steps`. |

`instance` is `{key, label, host}`, e.g. `{"key": "beta", "label": "Beta", "host": "school.beta.instructure.com"}`.

```json
{
  "term_id": 121,
  "dates": {
    "main":   {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-14"}},
    "gaming": {"exam1": {"open": "2026-09-06", "close": "2026-09-12"},
               "exam2": {"open": "2026-11-08", "close": "2026-11-18"}}
  }
}
```

## Configuration

The tool has no settings of its own. It uses the shared settings from
`elearning_shared.config`:

| Variable | Use |
| --- | --- |
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Canvas instance and API token (or the `_TEST`/`_BETA`/`_PROD` pair chosen by `CANVAS_ENV`). The token needs blueprint and course-editing rights for Update. |
| `CANVAS_ACCOUNT_ID` | Account whose courses and blueprints are searched, and whose terms are read (the same id on Beta and Test). |
| `CANVAS_BASE_URL_BETA`, `CANVAS_BASE_URL_TEST` | Optional. Beta's and Test's URLs. Without them they follow Instructure's naming from the live URL (`school.instructure.com` → `school.beta.instructure.com` / `school.test.instructure.com`); a live URL of another form leaves them not configured. |
| `CANVAS_TOKEN_BETA`, `CANVAS_TOKEN_TEST` | Optional. Tokens for Beta and Test; without them the live `CANVAS_TOKEN` is used, which works there when it was made before the last refresh. |

Choosing Beta or Test on the form is an exception to the dashboard's "no
Canvas instance choice" convention (`CONVENTIONS.md`), kept to this tool so
the update can be tried out first. Beta and Test runs don't use the
dashboard's persistent cache, whose keys don't include the host.

## How it works

### Reading (Review and Prepare)

Every request is a GET.

1. **Term.** `GET /accounts/:id/terms/:term_id` gives the name and dates. An
   unknown term fails the job.
2. **Sections.** One account course listing for the term, searching `THE-1`,
   keeps courses whose code starts `THE-101`, `THE-110` or `THE-115` (only
   the ticked ones in Update), published or not. Sandboxes like
   `SND-THE-101-OL`, blueprints, and GK sections (`THE-101-GK`,
   `THE-101-GK-CC`) are dropped.
3. **Blueprints.** One account listing with `blueprint=true`, searching
   `THE-1`, minus any named "archived" and sandboxes (`SND-…`). Each
   candidate's quizzes are searched for "CCC Assessment"; one with no "CCC
   Assessment Exam 1/2" isn't a Catechism blueprint. For the rest: the
   blueprint template (last sync), unsynced changes, associated courses
   (with their term names) and modules (5 calls each).
4. **Sections, one by one** (20 at a time): exam quizzes, modules, pages
   matching "Catechism Assessment Information", and assignment groups with
   their assignments (4 calls each).
5. **Rules** (`checks.py`, no Canvas calls) turn that into issues.

How things are recognised:

- An exam is a quiz whose title contains "CCC Assessment Exam 1" or "… Exam 2".
- "Locked" in a blueprint is Canvas's `restricted_by_master_course`. In a
  section, a copy "from the blueprint" has `is_master_course_child_content`
  (exams and pages alike); a duplicate without it is the one the Scribe says
  to delete (no lock icon).
- **Campus.** A course code with `-GA` (`BP-THE-101-GA`, `THE-115-GA-1`) is
  Gaming, Austria and uses the Gaming dates; everything else, online included,
  the main-campus dates. Section letter `-G` isn't Gaming.
- **Dates.** "Available from" 12:00 AM on the open date, "Due" and "Until"
  11:59 PM on the close date, Eastern time, compared to the minute
  (11:59:00 and 11:59:59 PM both match). Blueprints are checked if used this
  term (all of them if none is yet).
- **Module placement.** The Catechism Assessment module must come right after
  the first module named "Week 2…" or "Module 2…" (not "Week 20"). Courses
  with no such module (the Gaming sections use dated modules) are only
  checked to have it among any "Week N" modules. Blueprints holding only the
  Catechism module aren't checked; their sections are.
- "Time limit/attempts differ from most blueprints": an exam whose settings
  differ from a clear majority of at least three blueprints.
- An empty "Assignments" group is only flagged when the course has other
  groups (Canvas keeps at least one).

One blueprint or section that can't be read is a row saying "Could not
check: …" plus a warning; the rest carries on.

### Which blueprint (Prepare)

`planning.choose_blueprint` picks each section's blueprint:

- Same course number, same campus (`-GA` with `-GA`).
- A THE-110 online section (`-OL`) goes with the term's season's online
  blueprint: "THE-110-OL Fall BluePrint" in a Fall term, "THE-110-OL Spring
  BluePrint" in a Spring term (the term's name says which). Names with
  anything after the season ("Fall26") are not the normal one.
- Every other section goes with its course's blueprint that isn't online.
  THE-101 and THE-115 online sections share `BP-THE-101` / `BP-THE-115`.
- A section already on an online blueprint stays on it, with a note.
  Moving it to another full-course blueprint would copy that whole course
  into it. (Fall 2026's eight THE-110 online sections are on "Fall26".)
- No match (a Summer term's online sections, a course with no blueprint for
  its campus) or two: the dropdown is left on "Don't update" with a note.

The dropdown offers every blueprint of the section's course number.

### Applying (Apply)

`update.run_catechism_apply` works through the plan with the final choices.
Every write is a step with its outcome; a failure never stops the run.

1. **Blueprints** that get at least one section:
   - `PUT /courses/:bp/quizzes/:id` sets `unlock_at`, `due_at` and `lock_at`
     (with `notify_of_update=false`).
   - `PUT …/blueprint_templates/default/restrict_item` locks an unlocked exam.
     A locked exam is edited as it is: the lock only stops edits in the
     sections, so it isn't unlocked first as in the Scribe.
   - `PUT /courses/:bp/modules/:id` with `module[position]` moves the
     Catechism module right after Week 2, and the modules are read back to
     check it landed there.
2. **Associations** with `PUT …/update_associations`: first every removal
   (sections moving to another blueprint, and courses from other terms on
   the blueprints in use, by their term name), then the additions. A course
   can only belong to one blueprint, so a section whose removal failed isn't
   added.
3. **Sync.** `POST …/blueprint_templates/default/migrations` for each
   blueprint in use, all at once, then `GET …/migrations/:id` every 5 seconds
   until `completed` (or `exports_failed` / `imports_failed`; 30 minutes at
   most). A blueprint whose exam dates couldn't be set isn't synced.
4. **Sections** whose blueprint synced, 8 at a time: read again (the sync
   changes them), then delete, in this order:
   - exam quizzes without `is_master_course_child_content`, when the
     blueprint's copy is there;
   - information pages without it, when the blueprint's copy is there (never
     the front page);
   - "Assignments" and "CCC Assessments" groups left empty by those deletions
     or already empty (never the last group);
   - Catechism Assessment modules left empty, when one with content stays.

   Then the module is moved right after Week 2, and checked.

   Anything not safe to decide is left as a note: no copy from the blueprint,
   two copies from it, no Week 2 module, a module still empty after the sync.

## Files

| Path | Contents |
| --- | --- |
| `checks.py` | The review rules: exam and campus recognition, expected dates, module placement, blueprint, date, peer and section issues. |
| `planning.py` | The update rules: which blueprint, a blueprint's changes, a section's clean-up. |
| `service.py` | `CatechismService`: the Canvas reads. |
| `orchestration.py` | `collect_review` (shared reading) and `run_catechism_review`. |
| `update.py` | `run_catechism_plan`, `run_catechism_apply` and `CatechismWriter` (the Canvas writes). |
| `routes.py` | The FastAPI router and the Excel writer. |
| `schemas.py` | Request and response models. |
| `tests/unit/` | Rule tests, a review, and Prepare and Apply against fake Canvases. |
| `tests/api/test_catechism_assessment_routes.py` (repo root) | Endpoint tests. |
| `frontend/src/tools/catechism_assessment/` | Page with the Review / Update tabs, form (with the Canvas buttons), progress card, results tables, plan and outcome views, and the `useCatechismReview` / `useCatechismUpdate` hooks. |

## Testing

```
.\.venv\Scripts\python.exe -m pytest tools/catechism_assessment tests/api/test_catechism_assessment_routes.py -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/catechism_assessment
```

## Known limitations / TODO

- Apply has been tested against fake Canvases and its plans against live
  and Beta data, but not yet run against a real Canvas; do the first run on
  Beta or Test, then on one course in Live.
- Apply can't be stopped halfway (only Prepare can be cancelled), and it
  can't be undone from the dashboard. Removed associations don't delete
  content in the sections; they stop it receiving syncs.
- The open and close times are fixed at 12:00 AM and 11:59 PM.
- Gaming is recognised only by `-GA`, online only by `-OL`, in course codes
  and blueprint names; the season's online blueprint only by "Fall
  BluePrint" / "Spring BluePrint" in its name.
- The Gaming sections have dated modules, no "Week 2", so their module is
  left where it is (noted in the outcome).
- Old associations are recognised by term name; a blueprint deliberately
  shared by two concurrent terms would lose the other term's courses.
- Matching is by title: a renamed exam, module, page or group won't be recognised.
- Classic Quizzes only; New Quizzes versions of the exams wouldn't be found.
