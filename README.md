# CETL Dashboard

One web dashboard for 20 Canvas LMS automation tools, built for a
university's Center for Excellence in Teaching and Learning (CETL). A FastAPI
backend hosts every tool under `/api/<tool_name>/`, and a single React app
gives each tool its own page. Long-running tools run as background jobs and
stream progress to the browser; results download as Excel/CSV/ZIP files.

> **About this copy.** This is a portfolio snapshot of a project that runs in
> production on a campus Windows Server (IIS + Windows Authentication). It is
> published with the institution's permission. Institution-specific details
> (host names, accounts, internal URLs) are replaced with `example`
> placeholders, and every sample of Canvas data is anonymized. Nothing here
> can reach a real Canvas instance without your own `.env`.

### Try it: demo mode

Run the whole dashboard with no Canvas account. Demo mode answers every
Canvas call from a built-in fake university (about 200 made-up people and
120 courses across five terms), so 17 of the 20 tools run end to end:
reports fill with plausible results, and the tools that write to Canvas
change the fake instead. A restart resets it. Gradebook Export and Teacher
Activity Report need a real browser login to Canvas, and Catechism Assessment
needs blueprint courses the fake doesn't model yet; each explains that on its
page. See [Demo mode](#demo-mode) for how it works.

    git clone https://github.com/spe-salvi/cetl-dashboard.git
    cd cetl-dashboard
    py -3.11 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    cd frontend; npm install; cd ..

Then, in two PowerShell windows at the repo root:

    $env:DEMO_MODE = "1"; $env:PYTHONPATH = "shared"
    .\.venv\Scripts\python.exe -m uvicorn api.main:app

    cd frontend; npm run dev

Open `http://localhost:5173`. The banner under the header links to sample
files for the tools that take an upload (the CAS report, the GK parent export,
LPI Management's three files). (macOS/Linux: `DEMO_MODE=1 PYTHONPATH=shared
.venv/bin/python -m uvicorn api.main:app`.)

### Highlights

- **20 tools, one shell.** Each tool is a self-contained package (router,
  schemas, service, orchestration, tests, README) plugged into a shared
  FastAPI app and a shared React shell. See `CONVENTIONS.md`.
- **Background jobs with live progress.** Long runs (a whole term's courses)
  run as async jobs that stream progress and warnings to the browser over
  Server-Sent Events, with cancel support.
- **A careful Canvas client.** Shared async client with retry and backoff on
  throttling, a SQLite-backed cache, and a workaround for Canvas's broken
  pagination links on filtered account queries.
- **Browser automation where there's no API.** Some data (New Quiz extra time,
  teacher activity, gradebook exports) is only in Canvas's web UI; those tools
  sign in with a headless Chromium (Playwright), including TOTP MFA.
- **Safe writes.** Tools that change Canvas have dry runs, previews and
  rollback files.
- **Tested.** About 3,100 backend tests (pytest) and 800 frontend tests
  (Vitest + Testing Library), all against fake Canvas data. Demo mode has
  its own end-to-end tests that run every tool against the fake Canvas.
- **Deployed with scripts.** `deploy/` installs the app as a Windows service
  behind IIS and pulls updates from `main` automatically (`DEPLOYMENT.md`).

## Documentation map

The whole project is documented in five places. Nothing else needs reading.

| You want to... | Read |
| --- | --- |
| Run the dashboard on your own computer | [Setup](#setup) and [Running](#running) below |
| Use or fix one tool | `tools/<tool_name>/README.md` (indexed in [Tools](#tools)); each starts with how to run it, then how to use it, its API, settings, how it works, files, tests and known limitations |
| Install or update it on the server | `DEPLOYMENT.md` |
| Keep the data files, term IDs and credentials current | [Recurring updates](#recurring-updates) below |
| Change code or add a tool | `CONVENTIONS.md` (the rules the code follows) |
| Know what's unfinished, planned, or needs a decision | `ROADMAP.md` |
| Understand why something was built the way it was | `docs/HISTORY.md` (the migration record, archived and not maintained) |

In production the code's home is the institution's GitLab (shown below as
`gitlab.example.edu/<group>/dashboard`); a copy on anyone's laptop is just a
working copy.

## Repo layout

    api/                       FastAPI app: startup/shutdown, /health, /api/cache/*, mounts every tool router
    shared/elearning_shared/   Shared Python package: Canvas client, cache, jobs, config, logging, paths, web login
    tools/<tool_name>/         One folder per tool (routes, schemas, service, orchestration, tests, README)
    frontend/                  React app (Vite + React Router); shell in src/, tool pages in src/tools/<tool_name>/
    tests/api/                 Route tests for the shell and every tool's HTTP API
    deploy/                    PowerShell scripts that install and update the server (see DEPLOYMENT.md)
    docs/                      Archived material (HISTORY.md)
    conftest.py                Keeps your .env out of test runs
    .claude/agents/            Instructions for the Claude Code "tool-sweeper" helper (optional)

## Setup

You need, on Windows:

- **Python 3.11, 64-bit** (the dashboard is developed and tested on 3.11.9; 3.12 should work
  but isn't tested). From python.org, not the Microsoft Store version.
- **Node.js 18 or newer** (22 LTS is what the server uses).
- **Git**.

Get the code and install the backend (PowerShell, in the folder you want the code in):

    git clone https://github.com/spe-salvi/cetl-dashboard.git cetl-dashboard
    cd cetl-dashboard
    py -3.11 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    .\.venv\Scripts\python.exe -m playwright install chromium   # only for tools that log in to Canvas's web UI
    copy .env.example .env                                      # then fill in the values (next section)

Install the frontend:

    cd frontend
    npm install

### Configuration (`.env`)

The backend reads its settings from `.env` in the repo root (never commit it;
`.gitignore` already excludes it). Start from `.env.example`. Save it as
UTF-8 **without** a BOM, or the first setting is silently ignored.

Values are read when first needed, not at startup, so the dashboard boots
without them and only the tools that need a missing value fail (with a 503
that names the variable).

| Variable | Needed for |
| --- | --- |
| `CANVAS_BASE_URL`, `CANVAS_TOKEN` | Every Canvas tool. The token's Canvas user needs admin rights on the account |
| `CANVAS_ACCOUNT_ID` | Tools that list a term's courses (the account they search, usually the root account, `1`) |
| `CANVAS_BACKDOOR_URL`, `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD`, `CANVAS_ADMIN_TOTP_SECRET` | Tools that log in to Canvas as a browser: Accommodations Audit (New Quizzes), Gradebook Export, Teacher Activity Report. The TOTP secret is only needed if that admin account has MFA |
| `CANVAS_ENV` + `CANVAS_BASE_URL_<TIER>` / `CANVAS_TOKEN_<TIER>` | Optional. `CANVAS_ENV=test`, `beta` or `prod` makes the whole dashboard use that tier's URL/token pair instead of the plain pair |
| `CETL_DATA_DIR` | Optional but recommended. One folder for the cache, logs, tool data and temp files, kept outside the code (e.g. `C:\cetl-dashboard-data`), so OneDrive doesn't sync them. Unset, they go in the repo folder |
| `CETL_ENV_FILE` | Optional. Path to a `.env` kept somewhere else (the server uses this) |
| `DASHBOARD_ADMINS` | Who can always open the **Permissions** page, e.g. `EXAMPLE\jdoe;EXAMPLE\asmith` (sign-in names as the Activity page shows them; commas or semicolons between). Read at startup: restart the service after changing it. Unset, nobody can manage permissions |
| `DASHBOARD_AD_GROUP` | The AD group IIS lets in (same as `setup-iis.ps1 -AllowedGroup`), e.g. `EXAMPLE\Dashboard Users`. Lets the Permissions and Activity pages show display names and offer the group's members (read on the server with ADSI, no password; see DEPLOYMENT.md, "Permissions"). Unset, sign-in names only |
| `CACHE_PATH`, `ACTIVITY_DB_PATH`, `PERMISSIONS_PATH`, `LOG_DIR` | Optional per-item overrides of `CETL_DATA_DIR`. Normally leave unset |

Tool-specific variables (default terms, worker counts, search lists, ...) are
listed in each tool's README; all of them have working defaults.

### When Canvas adds a new term

Term pickers on the forms load Canvas's own term list, so a new term shows up
there by name with no changes. A few settings hold Canvas term **IDs** and have
to be updated by hand. Canvas term IDs are not in date order (Fall 2024 = 120,
Spring 2025 = 114), so look each one up rather than guessing from the last one:
Canvas Admin > Terms, or `GET /api/terms` on the dashboard backend.

| Where | What to change | When |
| --- | --- | --- |
| `tools/delete_inactive/term_config.py` | `SUMMER`, `FALL`, `SPRING` and `LAST_REVIEWED` (the tool warns once it is a year old) | Start of each academic year |
| `TII_TERMS` in `.env`, or `DEFAULT_TERMS` in `tools/tii_clarity_courses/config.py` | Add the new term's ID. These are the terms scanned when no term is picked on the form | Each new term |
| `CANVAS_TERM_ID` (Course Content Downloader), `ENROLLMENT_TERM_ID` (Gradebook Export), `READYGO_DEFAULT_TERM` (ReadyGo Feed) in `.env` | Only if set: each is the term a form's "default term" option uses | Each new term |

A change to `.env` takes effect after the backend restarts (on the server,
`C:\apps\dashboard-config\.env`, then `Restart-Service cetl-dashboard`); a code change needs a
redeploy (`DEPLOYMENT.md`, "Updating").

Some tools also need **data files** that aren't in git (student records). They
live in `<CETL_DATA_DIR>\data\<tool_name>\`: Accommodations Audit's approved
accommodations report and LPI Management's files. See those tools' READMEs.

## Running

Two windows, both from the repo root.

Backend (port 8000):

    $env:PYTHONPATH = "shared"
    .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload

Check it with `http://localhost:8000/health`; the API docs (every endpoint,
with a "Try it out" button) are at `http://localhost:8000/docs`.

Frontend dev server (port 5173; forwards `/api` to the backend on 8000):

    cd frontend
    npm run dev

Then open `http://localhost:5173`. The home page lists every tool.

`--reload` restarts the backend when you save a Python file. Restarting ends
any running job and forgets finished results (they're kept in memory only).

`npm run build` produces `frontend/dist/` for deployment; you don't need it
locally.

## Demo mode

`DEMO_MODE=1` (in the environment or `.env`) runs every tool against a fake
Canvas instead of a real one. It needs no token and makes no network calls.

- **Where it lives:** `shared/elearning_shared/demo/`. `world.py` generates the
  fake university from fixed seeds (so it looks the same on every run):
  terms, sub-accounts, faculty and students, courses with SIS IDs in the
  real naming scheme, enrollments, and per-course tabs, modules, pages,
  files, assignments, Classic and New Quizzes, submissions and analytics.
  The Accommodations Audit's sample course is the anonymized Canvas data in
  `tools/accommodations_audit/dumps/`. `fake_canvas.py` serves the Canvas
  REST endpoints the tools call. `samples.py` builds the upload files
  (offered by the banner and at `/api/demo/samples/<name>`).
- **How it plugs in:** three small hooks, nothing tool-specific.
  `elearning_shared.config` calls `demo.apply_demo_env()`, which overwrites
  the Canvas URL, token and account ID, so a real token in `.env` is never
  used, and moves all data to `.demo-data/`. `CanvasClient` and the app's
  shared `httpx` client get an `httpx.MockTransport` that routes every
  request to the fake. `api/main.py` turns away runs of the tools that
  can't run in the demo and serves `/api/demo` for the banner. The
  Accommodations Audit reads New Quiz extra time from the fake instead of
  the New Quiz LTI service (`DemoParticipantSource`).
- **Who you are:** every visitor is signed in as `DEMO\visitor`, an admin
  (`DemoUserMiddleware` stands in for IIS), so the **Permissions** and
  **Activity** pages are on show. Permissions start with six made-up staff
  in the office's roles and a made-up AD group; save, enforce or change
  anything, and it resets at the next restart. The visitor stays an admin
  whatever is saved, so nobody can lock the demo.
- **Writes:** Publish Courses, Delete Inactive Enrollments, and the portfolio
  tools change the fake in memory. Restarting the backend starts over (the
  demo cache is cleared at startup).
- **Not in the demo:** Gradebook Export and Teacher Activity Report (they
  scrape Canvas's web pages through a signed-in browser), and Catechism
  Assessment (it works on blueprint courses and their sync history, which the
  fake doesn't model yet). Respondus Settings runs its Audit but not its
  Update, which copies from a source course the fake doesn't have.
- **Tests:** `tests/api/test_demo_mode.py` runs every tool end to end in
  demo mode. Everywhere else the test suite forces demo mode off.

### Live demo on Render

The `Dockerfile` builds the whole demo as one container: Node builds the
React app, then FastAPI serves both `/api` and the built pages
(`SERVE_FRONTEND=1`, see `api/frontend.py`). `DEMO_MODE` is baked into the
image, so it holds no Canvas credentials and can't reach a real Canvas.
`render.yaml` is a Render Blueprint for it.

1. In Render: **New > Blueprint**, connect this GitHub repository, and apply.
   Render builds the image (a few minutes) and gives the service a
   `*.onrender.com` URL. `/health` is the health check.
2. Every push to `main` redeploys.

On the free plan the service sleeps after about 15 minutes without visits,
and the next visit takes up to a minute to wake it. Every wake-up or
redeploy is a fresh start, so the fake data resets. Because the demo is
public, uploads are capped at 10 MB in demo mode. Locally, the same image
runs with `docker build -t cetl-dashboard-demo .` and
`docker run -p 8000:8000 cetl-dashboard-demo`.

The campus server does not use any of this: there, IIS serves the frontend
and the backend runs as a Windows service (`DEPLOYMENT.md`).

## Testing

There is no automatic testing on GitLab, and once the server's automatic updates are
on, merging into `main` deploys within minutes (`DEPLOYMENT.md`, "Updating"):
**run all three before merging.**

    .\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider    # backend (about 3,100 tests)
    cd frontend
    npm test                                                       # frontend (about 800 tests)
    npm run build                                                  # the production build must succeed

No `PYTHONPATH` is needed for pytest (`pyproject.toml` sets it). Tests never
read your `.env` and never call Canvas: they use fakes, so they pass on any
machine.

One tool only:

    .\.venv\Scripts\python.exe -m pytest tools/<tool_name> tests/api/test_<tool_name>_routes.py -q -p no:cacheprovider
    cd frontend; npx vitest run src/tools/<tool_name>

Just the shell and shared package:

    .\.venv\Scripts\python.exe -m pytest shared tests/api/test_health.py tests/api/test_lifespan.py tests/api/test_cache_routes.py -q -p no:cacheprovider

Integration tests (`pytest -m integration`) are the exception: they use your
real `.env` and talk to live Canvas. They're never run by default.

## Tools

Every tool has its code in `tools/<folder>/`, its page in
`frontend/src/tools/<folder>/`, and a README in `tools/<folder>/README.md`.

- **Writes to Canvas** means the tool changes Canvas data. Preview or dry-run
  first, and try new versions on a sandbox course or the beta instance. The
  others only read.
- **Browser login** means the tool signs in to Canvas's web pages automatically
  with the admin account in `.env` (`CANVAS_ADMIN_*`), using Chromium. If that
  account changes, these break (see "Changing the Canvas credentials").

| Tool | Folder | What it does | Writes to Canvas | Browser login |
| --- | --- | --- | --- | --- |
| [Accommodations Audit](tools/accommodations_audit/README.md) | `accommodations_audit` | Two reports: checks Canvas quizzes against the Center for Student Success approved-accommodations report (extra time, split tests, spell check), and a stand-alone list of students with later quiz dates or additional attempts | No | Yes (New Quiz extra time and attempts) |
| [Canvas String Search](tools/canvas_string_search/README.md) | `canvas_string_search` | Finds every place a piece of text (e.g. an outdated link) appears in one or more courses | No | No |
| [Canvas Tab Auditor](tools/canvas_tab_auditor/README.md) | `canvas_tab_auditor` | Lists which courses in given terms have a tool or tab in their course navigation | No | No |
| [Catechism Assessment](tools/catechism_assessment/README.md) | `catechism_assessment` | Review: checks a term's CCC Assessment exams against the dates entered (Main campus & online, and Gaming): each THE-101/110/115 blueprint's dates, locks, sync and associations, and each section's clean-up after the sync. Update: sets the blueprints' exam dates, the associations, syncs, and cleans up the sections | Yes (Update) | No |
| [Course Content Downloader](tools/download_course_content/README.md) | `download_course_content` | Exports every course in a term as Common Cartridge (.imscc) and packs them into one encrypted ZIP | No | No |
| [Delete Inactive Enrollments](tools/delete_inactive/README.md) | `delete_inactive` | **Permanently deletes** inactive enrollments for a term, with a dry run and a SIS rollback CSV. Its optional cutoff date replaces the old `delete_inactive_late` tool | **Yes** | No |
| [GK Student Activity](tools/gk_student_activity/README.md) | `gk_student_activity` | Lists students in a spring term's GK Chesterton dual-enrollment (`-GK`) courses who have never opened their course, with parent emails from a Slate export | No | No |
| [Gradebook Export](tools/gradebook_export/README.md) | `gradebook_export` | Downloads every course's gradebook CSV for a term into one encrypted ZIP | No | Yes |
| [LPI Management](tools/lpi_management/README.md) | `lpi_management` | Builds the IASystems course-evaluation Request List from the Section Master export | No | No |
| [MS LTI Report](tools/ms_lti_report/README.md) | `ms_lti_report` | Finds courses in a term that still use the Microsoft OneNote / Office 365 LTI tools | No | No |
| [Online Student Activity](tools/ol_student_activity/README.md) | `ol_student_activity` | Per-student scores, missing/late work, page views and activity for every online section in a term | No | No |
| [PDF to DOCX](tools/pdf_to_docx/README.md) | `pdf_to_docx` | Converts one uploaded PDF to an editable Word file (no Canvas) | No | No |
| [Portfolio Copy](tools/portfolio_copy/README.md) | `portfolio_copy` | Copies existing faculty portfolios into the Faculty Awards or Tenure & Promotion review sub-accounts | **Yes** | No |
| [Portfolio Provisioning](tools/portfolio_provisioning/README.md) | `portfolio_provisioning` | Creates the faculty portfolio course for new hires (single or Excel batch) | **Yes** | No |
| [Publish Courses](tools/publish_courses/README.md) | `publish_courses` | Bulk publishes or unpublishes a term's courses, with a dry-run preview | **Yes** | No |
| [ReadyGo Feed](tools/readygo_feed/README.md) | `readygo_feed` | Builds the per-segment course-feed CSVs uploaded to ReadyGo each term | No | No |
| [Respondus Settings Audit](tools/respondus_settings/README.md) | `respondus_settings` | Audit: checks each course in given terms has the materials and settings LockDown Browser needs. Update: for courses with Respondus exams, turns the LockDown Browser tab on and sets up the "Respondus Lockdown Browser" module (links, guides and practice quizzes copied from E-Learning File Sharing, publishing) | Yes (Update) | No |
| [Teacher Activity Report](tools/teacher_activity_report/README.md) | `teacher_activity_report` | Per-student teacher-activity spreadsheet for a term's online sections (scrapes Canvas's teacher-activity page) | No | Yes |
| [TII Clarity Courses](tools/tii_clarity_courses/README.md) | `tii_clarity_courses` | Finds assignments using Turnitin Clarity across terms and exports the Clarity feed file | No | No |
| [Users Without SIS ID](tools/users_without_sis_id/README.md) | `users_without_sis_id` | Lists every Canvas user under an account who has no SIS ID | No | No |

Not in the dashboard: `respondus_seats` (Respondus seat count) was removed on
2026-10-22 at CETL's request; its code is in git history before that date.
`support_log` (Support Log Builder) was removed on 2026-11-18 for the same
reason.
`delete_inactive_late` was merged into Delete Inactive Enrollments as its
optional cutoff date.

## Recurring updates

Things that go stale on their own. None of them is automatic: each is
refreshed on a tool's page, in `.env`, or in code, as the tables say. A change
to `.env` needs a backend restart; a code change needs a deploy
(`DEPLOYMENT.md`, "Updating").

### Data files

Uploaded on the tool's page and kept in `<CETL_DATA_DIR>\data\<tool>\` (on the
server, `C:\apps\dashboard-data\data\`). They hold student or staff data, so
they are backed up with the server and never committed to git.

| What | Tool and where on its page | When to refresh |
| --- | --- | --- |
| Center for Student Success approved-accommodations report (.xlsx) | Accommodations Audit, the report upload | Whenever the Center for Student Success issues a new report. Every audit compares against the stored copy, so check it is the current one before each term's audit |
| Section Master export | LPI Management, **Stored files** | Each term, as soon as the new export is produced (the run can also take a one-off override) |
| Online Natural Science Core list | LPI Management, **Stored files** | When the list of core courses changes |
| Historical evaluation CSVs (one per past term) | LPI Management, **Stored files** | After each term's evaluation list is final, add that term's CSV. Uploading a file with the same name replaces that term |
| Slate export of Partnership students and parent emails | GK Student Activity, **Parent emails** card | When Admissions sends a newer export; at least before each spring's GK run (**Replace file**) |

### Settings in `.env` or code

| What | Where | When |
| --- | --- | --- |
| Canvas term IDs | [When Canvas adds a new term](#when-canvas-adds-a-new-term) | Each new term, and `delete_inactive`'s file at the start of each academic year |
| Portfolio sub-account IDs | `tools/portfolio_copy/profiles.py` and `tools/portfolio_provisioning/config.py` | When the Faculty Awards, Tenure & Promotion or faculty-portfolio sub-accounts are reorganised in Canvas. Deliberately in code, so the change is reviewed and deployed |
| Library link fragments | `LIBRARY_SEARCH_STRINGS` in `.env` (Canvas String Search, library mode) | When the library's link domains change |
| Turnitin Clarity launch URLs | `tools/tii_clarity_courses/service.py` | If Turnitin changes its launch URLs; matching stops silently, so check after a Turnitin upgrade |
| Python package pins | `requirements.txt` | Occasionally, or when a security fix is needed (see "Common maintenance tasks") |

### Credentials and access

| What | Where | When |
| --- | --- | --- |
| Canvas API token (`CANVAS_TOKEN`, and the `_BETA` / `_TEST` ones) | `.env` on the server and every laptop that has one | Before its expiry date if it was made with one, and whenever the account it belongs to changes ([steps](#the-api-token-canvas_token)) |
| Canvas admin login password and MFA secret (`CANVAS_ADMIN_*`) | `.env` | Whenever the password is rotated or MFA is re-registered; both when the account changes ([steps](#the-admin-login-canvas_admin_)) |
| GitLab deploy tokens (the clone credentials and the auto-update token) | Server: Credential Manager and `C:\apps\dashboard-config\gitlab-credentials` | Before their expiry date if one was set, or when revoked (`DEPLOYMENT.md`, "Day to day") |
| HTTPS certificate | The IIS site binding | When IT renews the wildcard certificate (`DEPLOYMENT.md`, "Day to day") |
| Who can open the dashboard | The AD group IIS allows | When someone joins or leaves CETL (`DEPLOYMENT.md`, "Day to day") |
| Who can change it | The server's local Administrators group; GitLab Maintainers | When people change. Keep at least two in each |

## Common maintenance tasks

- **A tool fails with a 503 naming a variable:** that setting is missing from `.env`
  (on the server, `C:\apps\dashboard-config\.env`). Add it and restart the backend.
- **"Canvas API error 401":** the Canvas token expired or was revoked.
  Make a new token (Canvas > Account > Settings > New Access Token, as an admin user),
  put it in `.env` as `CANVAS_TOKEN`, restart.
- **Automatic Canvas login fails:** check the `CANVAS_ADMIN_*` values still work by logging
  in to the backdoor URL in a browser. If MFA was reset, the TOTP secret changed too.
  To switch to a different account, see "Changing the Canvas credentials" below.
- **Something went wrong in a run:** read the day's log, `<CETL_DATA_DIR>\logs\elearning_YYYY-MM-DD.log`
  (`logs\` in the repo folder if `CETL_DATA_DIR` is unset).
- **Clear cached Canvas data** (e.g. a renamed course still shows its old name): the
  cache cards on the home page each have an **Invalidate** button (or
  `POST /api/cache/invalidate/{namespace}` in `/docs`). Deleting the cache file while the
  backend is stopped clears everything; it's rebuilt as tools run.
- **Upgrade a Python package:** change its pin in `requirements.txt`, reinstall, run all
  the tests, then deploy.
- **A new term starts, a report or export is reissued, a token or certificate expires:**
  see [Recurring updates](#recurring-updates).
- **Add a tool:** see [Adding a tool](#adding-a-tool).
- **Remove a tool:** delete `tools/<tool>/`, `frontend/src/tools/<tool>/` and
  `tests/api/test_<tool>_routes.py`; remove its import and `TOOL_ROUTERS` entry from `api/main.py`, the `TOOLS`
  list in `frontend/src/App.jsx` and `TOOL_INFO` in `frontend/src/toolCatalog.js`; lower
  the tool count in `frontend/src/App.test.jsx`;
  take it out of the table above and out of `ROADMAP.md`, and add a line to the
  "Not in the dashboard" note.

## Changing the Canvas credentials

The dashboard uses two Canvas identities, both in `.env` (on the server,
`C:\apps\dashboard-config\.env`). Change either one the same way: edit `.env`,
save it as UTF-8 without a BOM, then restart the backend (on a laptop, stop
uvicorn with Ctrl+C and start it again; on the server, `Restart-Service cetl-dashboard`
in an administrator PowerShell). Changes are only read at startup.

### The admin login (`CANVAS_ADMIN_*`)

Gradebook Export, Teacher Activity Report and Accommodations Audit (New Quizzes)
open Canvas in a hidden browser and sign in as this account through the
"backdoor" login page, which skips campus SSO. If the account has MFA, the
dashboard types the 6-digit code itself, from the account's MFA secret key.

| Variable | What to put there |
| --- | --- |
| `CANVAS_BACKDOOR_URL` | The Canvas-only login page, e.g. `https://example.instructure.com/login/canvas`. Doesn't change when the account does |
| `CANVAS_ADMIN_USERNAME` | The account's Canvas login (the username typed on that page) |
| `CANVAS_ADMIN_PASSWORD` | Its password |
| `CANVAS_ADMIN_TOTP_SECRET` | Its MFA secret key (see step 2). Leave empty if the account has no MFA |

To move to a different account (e.g. from a person's own account to a shared one):

1. **Get the account.** It needs a Canvas login and password that work on the
   backdoor page (not only SSO), and admin rights on the root account (the tools
   read every course's gradebook, teacher activity and quizzes). Check you can
   sign in to the backdoor URL with it in a private browser window.
2. **Get its MFA secret key.** Signed in as that account, re-register its MFA
   device (Canvas: **Account > Settings**, then the multi-factor authentication
   link in the right-hand column; the wording varies between Canvas versions).
   Canvas shows a QR code to scan with an authenticator app.
   - The secret key is inside that QR code. If Canvas also shows it as text,
     copy it. If not, scan the QR code with a phone's camera or a QR-reader app
     (not the authenticator): it reads as a link like
     `otpauth://totp/Canvas:name?secret=JBSWY3DPEHPK3PXP&issuer=Canvas`.
     The key is the part after `secret=` up to the next `&`.
   - Also scan the same QR code into an authenticator app on a phone the team
     controls, so a person can still sign in as the account by hand.
   - Finish the registration by typing the 6-digit code Canvas asks for.
   - Treat the key like the password: anyone with it can make MFA codes.
3. **Edit `.env`:** set `CANVAS_ADMIN_USERNAME`, `CANVAS_ADMIN_PASSWORD` and
   `CANVAS_ADMIN_TOTP_SECRET` (the key only, no spaces or quotes). Restart the backend.
4. **Check the key** (optional) from the repo root; the 6 digits it prints should
   match the authenticator app:

       .\.venv\Scripts\python.exe -c "import pyotp; print(pyotp.TOTP('PASTE-KEY-HERE').now())"

5. **Check the login:** run Teacher Activity Report or Gradebook Export on a small
   term. Progress should show "Logging in to Canvas (automatic, with MFA)..." and
   then carry on to the courses. If it fails, the message says whether the
   password or the MFA step was rejected; the day's log has the detail.
6. **Retire the old values.** Remove the old account's lines from every `.env`
   that had them (laptops and server). The old MFA key has been stored in files,
   so re-register MFA on the old account too, which makes the old key useless.

### The API token (`CANVAS_TOKEN`)

Every tool calls the Canvas API with this token, as the Canvas user who made it.
It should belong to a shared admin account (it can be the same account as above),
not a person's own login, which stops working if that login is ever disabled.

1. Sign in to Canvas as that account. **Account > Settings > + New Access Token**;
   give it a purpose such as "CETL Dashboard" and no expiry date (or note the date).
2. Copy the token (Canvas shows it once) into `.env` as `CANVAS_TOKEN`. Restart.
3. Check: any read-only tool on one term, e.g. Canvas Tab Auditor.
4. Delete the old token in the old account's **Account > Settings** ("Approved
   Integrations"), so it can't be used again.

Beta and test tokens (`CANVAS_TOKEN_BETA`, `CANVAS_TOKEN_TEST`) work the same way,
made on the beta/test Canvas instance.

## Adding a tool

Follow `CONVENTIONS.md` ("Tool structure", "Router pattern", "Definition of
done"): create `tools/<tool_name>/` (with its own `__init__.py`), mount its
router in `api/main.py` (an import plus an entry in `TOOL_ROUTERS`, which also puts it
behind its permission check and on the Permissions page), add its page to the `TOOLS` list in
`frontend/src/App.jsx` (kept in alphabetical order by label), give it its
Tool Guide text in `frontend/src/toolCatalog.js` (mark a tool that changes
Canvas with `changesCanvas: true`), put it in a role in `DEFAULT_ROLES` in
`api/permissions.py` for new installs (on the live dashboard, pick its role on
the **Permissions** page; until then it shows under "Other tools"), raise the tool count in
`frontend/src/App.test.jsx`, write its README (same sections as the others),
and add it to the table above. Copying the closest existing tool is the
fastest start.

A new tool's actions show up on the **Activity** page (`/activity`) without any
code in the tool: the API records every POST/PUT/PATCH/DELETE and download
under `/api/<tool_name>/`, and how each job ended (`api/activity.py`).

The sidebar, the home page and the dashboard's **Tool Guide** page (`/guide`)
group the tools by the roles on the **Permissions** page (each tool is in at
most one role; `/api/me` sends them), with the Canvas-changing tools in their
own group. Move a tool to another role or rename a role there; reword a
tool's description in `toolCatalog.js`.
