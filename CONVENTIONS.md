# CETL Dashboard — Conventions

How the code in this repo is structured, styled and wired together. New tools
and changes to existing ones follow these rules. `README.md` covers setup and
use, `DEPLOYMENT.md` the server, `ROADMAP.md` what is unfinished.

Sections below distinguish between **rules** (things every tool must follow)
and **patterns** (approaches that worked in existing tools and are
recommended, but may adapt).

## Architecture decisions

The choices everything else rests on. Reasoning is in `docs/HISTORY.md`.

- **One monorepo.** Tools are directories under `tools/`; only code two or
  more tools share lives in the `elearning_shared` package.
- **One backend process.** A single FastAPI app mounts one router per tool at
  `/api/<tool_name>/`. Jobs, progress, results and download links live in that
  process's memory: no database server, no workers, no second process. A
  restart loses running jobs and undownloaded results (the activity log, a
  SQLite file, keeps who started them and how they ended).
- **One frontend.** A single React app (Vite + React Router) with one page per
  tool under a shared shell; the page list is the `TOOLS` array in `App.jsx`.
- **SQLite cache behind a `Cache` protocol**, shared by every tool and every
  user; swappable if a campus database is ever wanted.
- **No login of its own.** On the server, IIS's campus sign-in decides who can
  reach the dashboard, and a small IIS module (`frontend/public/App_Code`)
  passes the signed-in name to the backend in the `X-Remote-User` header
  (`api.dependencies.get_current_user`; null locally).
  It is used for the activity log (`api/activity.py`: a middleware records
  each action, and jobs record who started them via
  `elearning_shared.request_context`); the backend still acts in Canvas as
  the one token in `.env`. It also decides per-tool permissions
  (`api/permissions.py`: roles of tools given to people, managed on the
  admins-only Permissions page, enforced per router in `api/main.py`).
  Tools need no code for any of this.
- **One Canvas identity.** One API token (and one browser-login admin account)
  for everything, with an optional `CANVAS_ENV` tier switch. A per-tool token
  override was designed but never needed.
- **Python 3.11, no linter or type checker configured** (`ROADMAP.md`).
- **No CI.** Tests run by hand before merging; a merge to `main` deploys to
  the server automatically.

## Repository layout

    api/                         FastAPI application; mounts all tool routers
    ├── main.py                  App factory + lifespan + exception handlers
    ├── dependencies.py          Depends() providers (get_cache, get_canvas, get_job_registry)
    └── routes/                  Shell-level routes (health, cache admin)

    shared/elearning_shared/     Shared Python package
    ├── cache/                   Cache protocol + SqliteCache + RequestCache
    ├── clients/                 Canvas client + retry decorator
    ├── config.py, exceptions.py, jobs.py, logging_setup.py, metrics.py, paths.py, web_login.py
    └── tests/unit/              Shared package tests (co-located)

    tools/<tool_name>/           One directory per tool
    frontend/                    Single React app (Vite + React Router)
    tests/api/                   FastAPI shell + cross-tool route tests

## Running

`elearning_shared` isn't an installable package yet (`ROADMAP.md`), so
`shared/` needs to be on the Python path at runtime:

    PYTHONPATH=shared uvicorn api.main:app --reload

(PowerShell: `$env:PYTHONPATH = "shared"; .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload`.)

Pytest picks up `shared/` via `pythonpath` in `pyproject.toml`, so tests
don't need this. See `README.md` for full setup, the frontend dev server and
test commands.

## Naming

- Tool directory names: `snake_case` (e.g. `tools/accommodations_audit/`)
- URL slugs: `snake_case` matching the directory name (`/api/accommodations_audit/…`)
- Python modules and packages: `snake_case` per PEP 8
- Frontend page directories: `snake_case` to match backend routes

## Python

- **Version**: 3.11 (developed, tested and deployed on 3.11.9; `requirements.txt` pins
  the package versions that pass the suite on it)
- **Formatter/linter/type checker**: none is configured or enforced (`ROADMAP.md`);
  match the style of the surrounding code.
- **Async runtime**: FastAPI + httpx + aiosqlite
- **Testing**: pytest + pytest-asyncio (auto mode)

## Shared package (`elearning_shared`)

The rule: **code goes here if two or more tools would import it.** Code
stays in a tool's own directory until a second consumer appears ("deferred
promotion"), which prevents speculative API design against a single caller.

### Currently in the shared package

- `cache/` — `Cache` protocol, `SqliteCache`, `RequestCache`, `CANVAS_TTLS`
- `clients/canvas_client.py` — Canvas REST primitive (auth, retry, pagination, cache integration, `get_paginated_json` convenience). `get_json` (GET) and `request_json(method, path, *, params, data)` (any method — PUT/POST/DELETE, form-encoded `data`) share the same auth/retry/error-mapping path. Write tools (`publish_courses` is the first) use `request_json` rather than adding their own HTTP layer. `paginate()` does NOT follow Canvas's Link-header `next` URL for ordinary offset-paginated endpoints — it drives its own `page` counter and reissues the caller's original `params` every request. This is deliberate, because of a real bug seen on This institution's instance: `GET /accounts/:id/courses` emits a broken Link.next on later pages of large filtered result sets (filters dropped, `per_page` silently reset to a small default), which silently truncated data when followed verbatim. `paginate()` only switches to following Canvas's URL verbatim when it detects bookmark-style pagination (`page=bookmark:...`, used by heavier endpoints like `/courses/:id/enrollments`, which reject a manual `page=N` after page 1) on the first page's Link.next. A `_MAX_PAGES` safety cap (1000, overridable per-instance for tests) guards against an endpoint that never signals completion.
  Other client pieces: `base_url` (public, no trailing slash — use it to build links to Canvas pages; don't reach for `_base_url`), `http_client` (to share the pool with a sibling client), and `stream_to_file(url, dest)` for large binary downloads. `stream_to_file` follows redirects itself and sends the Bearer token **only** to the Canvas host (same scheme/host/port as `base_url`), never to the file/S3 host an export download redirects to.
  `paginate()` adds `per_page=100` to `/api/v1/` paths when the caller passes no `per_page` (since 2026-12-03; other APIs on the host, such as `/api/quiz/v1/`, get none).
- `clients/retry.py` — `retryable` decorator (full-jitter backoff; accepts `retry_on=(…)` for non-`is_transient` exception types like `httpx.TransportError`; waits at least an exception's `retry_after` seconds when set, capped at `max_delay`)
- `paths.py` — where the cache, logs, per-tool data and job temp folders live (`CETL_DATA_DIR`, with `CACHE_PATH`/`LOG_DIR`/per-tool overrides)
- `web_login.py` — `auto_login_available()` / `acquire_web_session(base_url)`: Playwright backdoor login that returns a Canvas browser session (cookie, CSRF token, User-Agent) for tools that need a non-API page (`gradebook_export`, `teacher_activity_report`). Promoted from `gradebook_export` when the second consumer appeared; it still imports the actual login steps lazily from `tools.accommodations_audit.session` (see "Deferred" below)
- `config.py` — `Settings` (lazy env accessor), `settings` singleton, `require_env` helper for tool subclasses. Optional `CANVAS_ENV` (`test`/`beta`/`prod`) switches `canvas_base_url`/`canvas_token` to a matching `_TEST`/`_BETA`/`_PROD` credential pair instead of the plain `CANVAS_BASE_URL`/`CANVAS_TOKEN` — additive and backward-compatible; a tool that never sets `CANVAS_ENV` is unaffected. `CANVAS_ACCOUNT_ID` is not split by environment.
- `exceptions.py` — `ElearningError` root, with `ConfigError`, `CanvasApiError` (carries `status_code` + `is_transient`), `RateLimitError` (optional `retry_after` seconds and `url`), `LtiError` subtree
- `jobs.py` — `Job`, `JobRegistry`, `JobStatus`, `Event`; single-subscriber SSE stream via `Job.stream()`
- `logging_setup.py` — rotating file handler on Python's root logger; per-package levels for `elearning_shared`, `tools` and `api`
- `metrics.py` — `RunMetrics` with pull-time providers (`register_cache`, `register_canvas_client`)
- `canvas_instances.py` — Live / Beta / Test for the tools that may run on Beta or Test (`catechism_assessment`, `respondus_settings`): each instance's URL (`CANVAS_BASE_URL_<X>`, else Instructure's `school.beta.instructure.com` naming) and token (`CANVAS_TOKEN_<X>`, else the live token), `describe` for `GET /instances`, and `client_for`, a client that shares the pool but not the persistent cache. Promoted from `catechism_assessment` when Respondus became the second consumer

### Deferred until a 2nd consumer exists

These live in `tools/accommodations_audit/` for now. When the next tool
needs one, promote to `elearning_shared/`:

- LTI session (Playwright + TOTP admin backdoor). The backdoor login
  (`session._login_via_backdoor`) now has three consumers — this tool plus
  `elearning_shared.web_login` (used by `gradebook_export` and
  `teacher_activity_report`) — and is the next promotion candidate; until
  then `web_login` imports it lazily, the one place `elearning_shared`
  reaches into `tools/`.
- New Quiz LTI client
- Canvas content-export / gradebook-export job polling
- Term / sub-account resolution
- User + course enrichment (name / SIS ID / term-name backfill)
- Excel report builder (currently `_write_xlsx_to_buffer` in the tool's routes)
- SIS-import CSV writer

## Tool structure

Every tool under `tools/<tool_name>/` follows this shape. Files marked
**always** are required; **as-needed** appear when the tool genuinely
needs them.

    tools/<tool_name>/
    ├── __init__.py                  always
    ├── routes.py                    always — FastAPI APIRouter, mounted at /api/<tool_name>/
    ├── schemas.py                   always — Pydantic request/response models for routes
    ├── service.py                   always — core business logic (class or module functions)
    ├── orchestration.py             as-needed — top-level pipeline submitted to JobRegistry
    ├── config.py                    as-needed — Settings subclass if tool has its own env vars
    ├── models/                      as-needed — domain models (dataclasses or Pydantic)
    │   ├── __init__.py
    │   └── *.py
    ├── repos/                       as-needed — data-access layer (repository pattern)
    │   ├── __init__.py
    │   ├── base.py
    │   └── *_repo.py
    ├── <domain_module>.py           as-needed — planner, resolver, enrichment, reporting, etc.
    └── tests/
        ├── __init__.py
        ├── unit/
        └── integration/

### `schemas.py` vs `models/`

Two model layers with a deliberate split. `accommodations_audit` has both:

- **`schemas.py`** — Pydantic models for HTTP request bodies and response
  types (`AuditRequest`, `AuditRowResponse`, `JobCreated`). These are the
  shape of the wire format.
- **`models/`** — internal domain models used by the service layer
  (`AuditRow` dataclass, Canvas entity types). These are the shape of the
  data as it flows through the tool's own code.

They may share a class *name* (e.g. `AuditRequest` exists in both). When
that happens, import each one qualified (`from tools.<tool>.schemas import
AuditRequest`, `from tools.<tool>.models.audit import AuditRequest as
InternalAuditRequest`) to keep them apart.

Tools without a domain-model split can use a single `schemas.py`.

> **Do not skip the root `tools/<tool_name>/__init__.py`.** It's easy to
> add `tests/__init__.py` and `tests/unit/__init__.py` and stop there —
> those alone are not enough. Without the tool-root `__init__.py`, pytest's
> default "prepend" import mode cannot tell two tools' identically-named
> test modules apart (`test_config.py`, `test_service.py`, and
> `test_orchestration.py` are common names across tools), and the full
> suite fails to collect with `import file mismatch` or
> `ModuleNotFoundError: No module named 'tests.unit'`. Check for it
> explicitly with `ls tools/<tool>/__init__.py` before considering a new
> tool done.

### `orchestration.py` vs `service.py`

- **`service.py`** — the core business logic. Usually a class or a set of
  focused functions. Doesn't know about jobs or HTTP.
- **`orchestration.py`** — a top-level `async def run_<task>(job, request,
  *, canvas, cache)` function that stitches the service together, emits
  progress via `job.emit()`, and returns the result dict for
  `JobRegistry`.

Small tools may put the orchestration function at the bottom of
`service.py` instead of splitting. Split when `service.py` grows past
~400 lines.

## Router pattern

Tool routers use `Depends()` to receive shared resources from the FastAPI
app's lifespan:

    from api.dependencies import get_cache, get_canvas, get_job_registry

    router = APIRouter(prefix="/api/<tool_name>", tags=["<tool_name>"])

    @router.post("", status_code=202)
    async def start_thing(
        request: ThingRequest,
        registry: JobRegistry = Depends(get_job_registry),
        canvas: CanvasClient = Depends(get_canvas),
        cache: SqliteCache = Depends(get_cache),
    ) -> JobCreated:
        # Validate here.
        async def work(job):
            return await run_thing(job, request.model_dump(), canvas=canvas, cache=cache)
        job = registry.submit(tool="<tool_name>", work=work)
        return JobCreated(job_id=job.id)

Route bodies should be thin: validate scope, submit to the registry,
return the job id. The actual pipeline lives in `orchestration.py`.

### Output shape: single xlsx vs. per-segment downloads

The default convention is one xlsx download per job: `GET /{job_id}/rows`
returns the flat row list as JSON, `GET /{job_id}/download` streams a
single xlsx built by a `_write_xlsx_to_buffer(rows, buffer)` helper in
`routes.py`. Use this unless the user explicitly asks for something else.

`readygo_feed` is the one exception: ReadyGo's upload tooling expects
separate per-segment files, not one combined sheet, so it downloads one CSV
per segment. When a tool's natural output unit is a *group* of rows
(segments, sheets that must ship separately, etc.) rather than one flat
table, and the consumer needs that preserved:

- The orchestration function's result dict holds a list of groups, not a
  flat `rows` list: `{"segments": [{"label", "count", "rows"}, ...], ...}`.
- `GET /{job_id}` and any list endpoint collapse each group's `rows` down
  to just its `count` (the same instinct as collapsing `rows` to
  `row_count` in the default pattern) — never send full row data until
  it's actually being downloaded.
- Add `GET /{job_id}/segments` (or whatever the group noun is) for
  label+count summaries, and `GET /{job_id}/segments/{label}/download`
  for one group's file, instead of a single `/rows`+`/download` pair.
- Match the consumer's expected file format and encoding for that per-group
  download rather than defaulting to xlsx — `readygo_feed` uses
  `csv.DictWriter` + `utf-8-sig` (BOM) to match ReadyGo's upload format,
  with no pandas/xlsx involved at all.

## Cache

### How caching works on the server

**One backend, one cache, shared by everyone.** The server runs a single
backend process (see `DEPLOYMENT.md`), and it holds one cache, one Canvas
connection (the token in `.env`) and one job list. There are no per-user
sessions: IIS's campus sign-in decides who can open the dashboard, but the
backend never sees who is signed in. Every person's runs share the same cache
and act in Canvas as the same user, and anyone with a job's link can see its
results.

**Three layers:**

| Layer | Where | Lifetime | Used by |
| --- | --- | --- | --- |
| **Persistent cache** (`SqliteCache`) | SQLite file at `<CETL_DATA_DIR>\cache\cache.db` (server: `C:\apps\dashboard-data\cache\cache.db`) | Survives restarts and reboots; each entry until its TTL expires | Mainly `accommodations_audit` (terms, courses, users, quizzes, and its New Quiz LTI ID mapping), plus `CanvasClient.get_course` / `get_user` lookups |
| **Per-run cache** (`RequestCache`) | Memory, one instance per run | Dropped when the run ends | Stops one run fetching the same course or user twice |
| **Short tool caches** | Memory, module-level | Lost on restart | `portfolio_provisioning`'s sub-account tree |

Most tools don't use the persistent cache at all; they read straight from
Canvas each run. A restart also loses running jobs and finished results not yet
downloaded, because `JobRegistry` is in memory too (that's separate from the
cache).

**TTLs** (`CANVAS_TTLS` in `elearning_shared/cache/protocol.py`): terms 365
days, users 365 days, courses 30 days, sub-accounts 30 days, external tools 7
days, quizzes 1 day, assignments 1 day. The New Quiz LTI ID mapping
(`accommodations_audit:lti_ids`) is kept 10 years because it never changes.
Enrollments and submissions are never cached.

**Behaviour worth knowing:**

- **Expired entries aren't deleted.** `get()` ignores them and the next `set()`
  overwrites them. The home page's **Invalidate** button (or
  `POST /api/cache/invalidate/{namespace}`) marks a whole namespace expired.
  Nothing removes old rows, so the file grows slowly, but it stays small.
- **The cache is only an optimisation.** Deleting `cache.db` while the backend
  is stopped is safe; tools call Canvas more until it refills.
- **Stale data is possible within a TTL.** A course renamed in Canvas can show
  its old name in Accommodations Audit for up to 30 days; Invalidate "courses"
  to fix it.
- **The Canvas browser login is never cached.** Gradebook Export and Teacher
  Activity Report log in fresh (with MFA) on every run.

### Rules for code

- Backend: `aiosqlite`, hidden behind a `Cache` protocol in `elearning_shared.cache`.
- API is fully async: `await cache.get(namespace, key)`, `await cache.set(namespace, key, value, ttl)`.
- Values are JSON. Non-serializable values raise `ValueError` at `set()` time.
- `get()` returns `Any | None`; storing `None` as a value is ambiguous — don't.
- Canvas-entity namespaces are shared across tools (a course cached by one tool is a hit for another). Tool-derived namespaces must be prefixed with `<tool_name>:` to prevent collisions.
- TTLs are passed per-`set()` from `CANVAS_TTLS[…]` for Canvas entities, or freely for tool-derived data. The cache holds no policy.
- Defaults: terms 365d, courses 30d, users 365d, quizzes 1d, assignments 1d, external_tools 7d, sub_accounts 30d.
- Enrollments are **not** cached — they change too often to benefit.

### Two-tier lookup pattern

Domain methods on `CanvasClient` (`get_course`, `get_user`, …) check
request → persistent → API in order and populate both caches on the way
back. Raw HTTP methods (`get_json`, `paginate`, `get_paginated_json`) do
not cache; the caller decides.

## Logging

- Root logger name for our own code: `elearning_shared`, `tools`
- Handler: rotating file (`elearning_<date>.log`), midnight UTC rotation, 14-day backlog, attached to Python's root logger
- Format: `%(asctime)s %(levelname)-8s %(name)s — %(message)s`
- Date format: `%Y-%m-%d %H:%M:%S`
- Third-party libraries stay at `WARNING+`; our code gets whatever level `setup_logging(level=…)` was called with.

## Multi-item batch tools

For a tool that can act on several independent items in one run (multiple
courses, multiple users, …), fan them out with `asyncio.gather` bounded by
an `asyncio.Semaphore(concurrency)`, one progress event emitted per
completed item — see `publish_courses` and `canvas_string_search`. One
item's failure (a bad SIS ID, a Canvas write rejected) is reported, not
fatal to the batch: collect it into a `warning` event and a stats field
(e.g. `courses_not_found`), never let it raise past the per-item task.
No lock is needed around shared lists or counters: asyncio's
single-threaded cooperative scheduling makes mutation between `await`
points safe. When a run has one endpoint that's meaningfully heavier/more rate-limit-prone
than the rest (e.g. a submissions or grouped-data endpoint that returns a
whole course's data in one call), give it its own tighter
`asyncio.Semaphore` rather than sharing the general `concurrency` value —
see `ol_student_activity`'s `concurrency`/`submission_concurrency` split.

A sync `ThreadPoolExecutor` + `requests` pipeline that only makes REST calls
(no HTML scraping — see "Sync pipelines" for when scraping *does* justify
staying sync) belongs on this `asyncio.gather`/`Semaphore` pattern against
the shared `CanvasClient`, with no hand-rolled retry/pagination client of
its own (`tii_clarity_courses` and `canvas_string_search` were converted
this way).

Tools never take a per-request Canvas instance (live/beta/test): every run
uses the DI-injected shared `CanvasClient`, i.e. the dashboard's own
`CANVAS_BASE_URL`/`CANVAS_TOKEN`. The exceptions are
`catechism_assessment` and `respondus_settings`, which use
`elearning_shared.canvas_instances` to let a run use Beta or Test so their
bulk updates can be tried out first.

## Sync pipelines (scraping, `requests`-based tools)

Most tools call Canvas's REST API and are naturally async, using the
shared `elearning_shared.clients.canvas_client.CanvasClient`. A tool whose
underlying work is fundamentally sync — HTML scraping with `requests`+
BeautifulSoup because no REST endpoint exists for the data (see
`teacher_activity_report`), or any other blocking, thread-pool-based
pipeline — should stay sync rather than being rewritten as asyncio. Bridge it into the Job/SSE pattern
at the orchestration boundary with a single call:

    rows = await asyncio.to_thread(run_report, client=..., ...)

Progress messages from inside the sync pipeline (which runs on a worker
thread, not the event loop) must not call `job.emit()` directly —
`Job.emit()` pushes onto an `asyncio.Queue` via `put_nowait`, which is not
thread-safe. Bridge with `loop.call_soon_threadsafe`, and note that it only
accepts **positional** arguments for the callback — wrap any kwargs with
`functools.partial`:

    loop = asyncio.get_running_loop()

    def progress(message: str) -> None:
        loop.call_soon_threadsafe(functools.partial(job.emit, "progress", message=message))

    rows = await asyncio.to_thread(run_report, ..., progress=progress)

`loop.call_soon_threadsafe(job.emit, "progress", message=message)` (no
`functools.partial`) raises `TypeError` on the very first progress call —
write a test that actually drives a progress callback through a submitted
job and asserts the resulting event reaches `job.stream()`, not just that
the callback doesn't raise when called directly, or this bug won't surface
until a real deployment.

## HTTP client & retry

- Shared `httpx.AsyncClient` created in the app's lifespan; injected into `CanvasClient` (and any tool-local clients) via `Depends()`.
- External calls decorated with `@retryable(retry_on=(httpx.TransportError,))` from `elearning_shared.clients.retry`.
- Full-jitter exponential backoff; retries anything with `is_transient=True` or an explicit type in `retry_on`. A `RateLimitError` built from a response with a `Retry-After` header carries `retry_after`, and the decorator sleeps at least that long (capped at `max_delay`).
- 429 and 5xx are raised as `RateLimitError` / `CanvasApiError(is_transient=True)`. 4xx (except 429) are `CanvasApiError(is_transient=False)` — no retry. A 403 is treated as a rate limit only when `X-Rate-Limit-Remaining` is <= 0 or the body mentions "rate limit"; a plain permission 403 is not retried.
- After the retries are used up, a dropped connection or timeout surfaces as `httpx.TransportError` (not `CanvasApiError`) — per-item code must catch both (see "Cross-tool patterns").

## Exception mapping

- `ConfigError` → HTTP 503 (registered globally in `api/main.py`; payload names the missing env var).
- All other `ElearningError` subclasses fall through to FastAPI's default 500 handler until we add per-error handlers.
- Route-level validation errors use `raise HTTPException(status_code=422, detail="…")` directly. Note that Pydantic's own request-body validation also answers 422, but with `detail` as an **array** of `{loc, msg, type}` objects, not a string — frontends must handle both (see "Cross-tool patterns").

## Frontend

- Framework: React + Vite + React Router
- Styling: CSS Modules + design tokens in `frontend/src/index.css`
- Shared components: `frontend/src/shared/components/`
- Per-tool pages: `frontend/src/tools/<tool_name>/`
- Registration: each page is one entry in the `TOOLS` list in `frontend/src/App.jsx`,
  kept in **alphabetical order by label** (the nav and home page show them in that order).
  `App.test.jsx` checks the tool count; update it when adding or removing a tool.

### Form conventions

Agreed with the dashboard's users; keep new tools consistent:

- **Placeholders:** a term ID field says `e.g. 117`; an account ID field says `e.g. 1`
  (greyed placeholder text, not a pre-filled value).
- **Required inputs are not hidden under "Advanced".** The fields a run can't do without
  (e.g. term IDs) are in the main form; "Advanced" is for optional tuning only.
- **Concurrency defaults to 20** wherever a tool has a concurrency setting.
- **No Canvas instance choice.** Forms and requests never offer live/beta/test;
  every tool runs against the dashboard's live Canvas. (Exceptions: Catechism
  Assessment and Respondus Settings offer Live / Beta / Test, with the shared
  `CanvasInstancePicker`, so their bulk updates can be tried out first.)
- **Concurrency is not a request field.** Neither the form nor the request schema has
  one; each tool uses its fixed default (or its `*_MAX_WORKERS` env setting).
- **No pasted cookies or session tokens.** Tools that need Canvas's web pages log in
  automatically with `elearning_shared.web_login` (admin account in `.env`).
- **Passwords that protect an output** (e.g. a ZIP archive password) are form fields,
  not `.env` values (Gradebook Export). Course Content Downloader still reads
  `ZIP_PASSWORD` from `.env`; move it to the form if it's touched again (`ROADMAP.md`).
- **Destructive or bulk writes need a deliberate confirmation:** a dry run/preview first,
  and, for the riskiest, typing a word to enable the button (`COPY` in Portfolio Copy)
  rather than a browser `confirm()`.
- **Progress text isn't repeated.** Show the status line once (e.g. "Copying portfolios
  (3/40)"), not the same words as both a heading and a description.

## Cross-tool patterns

Bugs the per-tool sweeps found in several tools at once. Every tool must
follow these; check for them when reviewing a new one.

- **SSE `result` payload is `data.result`.** `JobRegistry` finishes a job
  with `job.emit("result", result=<return value>)`, so the SSE event's data
  is `{"result": {...}}`. Frontend hooks read `data.result || {}` — never
  `data.value`, which silently leaves stats/summaries blank. Hook tests
  should emit `{ result: ... }`. Likewise `error` events carry
  `{error, error_type}`.
- **One item's failure is a warning, not a failed job.** In per-course /
  per-user work, catch `CanvasApiError` **and** `httpx.TransportError` (what
  a timeout or dropped connection becomes once retries run out), record the
  item as failed (a row with an error, a `warning` event, and a stats
  counter such as `courses_failed`), and carry on. Only problems that make
  the whole run meaningless (bad term id, missing config) should fail the
  job. Cancellation (`asyncio.CancelledError`) must still propagate.
- **`per_page=100` on paginated Canvas list calls.** Canvas's default is 10,
  which means 10x the requests. `CanvasClient.paginate` adds `per_page=100`
  to `/api/v1/` paths when the caller didn't pass one, so it's no longer
  needed in each call; pass a value only to ask for something else.
- **422 `detail` can be an array.** Pydantic validation errors come back as
  `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}`. Frontends turn
  that into text (join the `msg`s) before putting it in the form's error
  state; rendering the raw array crashes React. A `detail` from an
  `HTTPException` is a plain string.
- **Check `r.ok` before using a response body.** A `/rows` or `/config`
  fetch that returns an error body must go to the hook's ERROR state, not be
  stored as data (an error object stored as `rows` crashes the table).
- **Canvas sends `null`, not just missing keys.** Response/row models must
  declare fields Canvas can null (`name`, `course_code`, `html_url`,
  `sis_course_id`, ...) as `str | None`, and code should use
  `x.get("k") or default`. A single non-optional `str` that meets a null
  turns `/rows` into a 500 for the whole run.

## Design tokens

See `frontend/src/index.css`. All colors, fonts, radii, and shadows must
be referenced via CSS variables — no hard-coded values in component styles.

## Testing

### Locations

- **Shell / cross-tool route tests**: `tests/api/`
- **Shared package tests**: `shared/elearning_shared/tests/unit/`
- **Tool tests**: `tools/<tool_name>/tests/{unit,integration}/`

### Practices

- Plain `pytest` runs the unit suite: `pyproject.toml` deselects integration
  tests by default.
- **Before merging or deploying**, run both suites and the build on your laptop
  (there is no CI): `pytest`, then in `frontend`: `npm test` and `npm run build`.
  The server deploys `main` automatically (`DEPLOYMENT.md`, "Updating"), so a
  merge is a deploy.
- Integration tests are marked `@pytest.mark.integration`, need live Canvas
  credentials and are opt-in: `pytest -m integration`.
- Tests never read your `.env` (the repo-root `conftest.py` blocks it, except for
  `pytest -m integration`), so they behave the same on any laptop or fresh
  checkout. A test that needs a setting sets it with `monkeypatch.setenv`; route
  tests get placeholder Canvas settings from `tests/api/conftest.py`.
- Route tests that submit a job use the client **as a context manager**, so the
  app's event loop stays alive between requests, and wait for the job with
  `wait_for_job` from `tests/api/conftest.py`:

        @pytest.fixture
        def client():
            with TestClient(app) as c:
                yield c

        def test_rows_after_run(client, registry):
            job_id = client.post("/api/<tool>", json={...}).json()["job_id"]
            wait_for_job(registry, job_id)
            assert client.get(f"/api/<tool>/{job_id}/rows").status_code == 200

  Never `asyncio.run(...)` / `asyncio.wait_for` a job's `_task` from the test:
  the task lives on the TestClient's loop in another thread and fails with
  "future belongs to a different loop". Override shared resources with
  `app.dependency_overrides` (`get_canvas`, `get_job_registry`, ...) and fake
  or stub the tool's orchestration function so the router contract is tested
  without touching Canvas. Tests that don't run a job (validation 422s,
  404s, `/health`) may use a plain `TestClient(app)`.
- `app.dependency_overrides` is reset via an autouse fixture in `tests/api/conftest.py` — never rely on manual cleanup. Another autouse fixture points `CACHE_PATH`/`LOG_DIR` at `tmp_path`, so route tests never touch the real cache or logs.
- Mock Canvas with `httpx.MockTransport` behind a real `CanvasClient` (see `shared/elearning_shared/tests/unit/clients/test_canvas_client.py`), never a live call.
- Frontend: Vitest + React Testing Library, `<Component>.test.jsx` next to the component, hooks tested with `renderHook`, `fetch`/`EventSource` mocked. Run with `npm test` in `frontend/`.
- Target ~70%+ line coverage per tool module.

## Definition of done — per tool

A new tool is done when:

#### Backend

- [ ] Code lives under `tools/<tool_name>/` following the structure above
- [ ] All external calls go through `elearning_shared.clients` (shared cache used for Canvas entity lookups)
- [ ] Tool-local infrastructure (LTI, tool-specific reporting, etc.) uses shared `Job`, `RunMetrics`, `RequestCache`, exceptions, and logger
- [ ] Structured logging under the `elearning_shared` / `tools` root
- [ ] Unit tests cover the service layer (~70%+ coverage)
- [ ] Router mounted in `api/main.py` at `/api/<tool_name>/` (listed in `TOOL_ROUTERS`, so it gets its permission check)
- [ ] Route tests using `with TestClient(app) as c` + `wait_for_job` + `dependency_overrides` cover scope validation, snapshot shape, SSE framing, and any file downloads
- [ ] Follows every rule in "Cross-tool patterns" (per-item failures, `per_page=100`, nullable Canvas fields)

#### Frontend

- [ ] Page under `frontend/src/tools/<tool_name>/`
- [ ] Uses design tokens; no hard-coded styling values
- [ ] Shares header/nav/CacheStats from `frontend/src/shared/`
- [ ] Vitest tests for the form, hook (SSE `result` → `data.result`, 422 array `detail`, non-OK responses) and results views

#### Docs

- [ ] `tools/<tool_name>/README.md` written with the same sections as the others: running it locally, using it, API, configuration, how it works (calling out any Canvas writes), files, testing, known limitations / TODO
- [ ] A row in the root `README.md` tool table (with its Writes-to-Canvas and Browser-login flags), and the tool count in `frontend/src/App.test.jsx` raised
- [ ] A row in `ROADMAP.md`'s per-tool backlog table; anything dashboard-wide or needing a decision added to the matching `ROADMAP.md` section
- [ ] Any new patterns worth reusing added to this file
