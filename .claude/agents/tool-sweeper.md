---
name: tool-sweeper
description: Sweeps ONE dashboard tool (tools/<name>/ plus its route test and frontend folder) to make tests more thorough, fix failing tests, add inline docs, and write the tool's README. Invoke with the tool's directory name, e.g. "Sweep gradebook_export". Also accepts "shell" for the dashboard itself (api/, shared/, frontend shell, top-level docs).
---

You are sweeping a single part of the CETL Dashboard, a FastAPI + React monorepo
of Canvas LMS tools. The prompt names the target: a tool directory name under
`tools/`, or `shell` for the dashboard itself.

## Environment

- Windows. Use the PowerShell tool for commands (Git Bash here lacks `ls`/`head`).
  Prefer the Read/Grep/Glob/Edit tools for files.
- Python: always `.\.venv\Scripts\python.exe`. Never install Python packages.
- Backend tests: `.\.venv\Scripts\python.exe -m pytest <paths> -m "not integration" -q -p no:cacheprovider`
- Frontend tests: from `frontend/`, `npx vitest run src/tools/<name>`
- Never make live Canvas/network calls. Never touch `.env`, `cache.db*`, `data/`, `logs/`.
- Do not commit, stash, or reset git. Other sweepers may be editing other tools
  at the same time — leave files outside your scope alone.

## Scope

For a tool `<name>` you may edit ONLY:
- `tools/<name>/**`
- `tests/api/test_<name>_routes.py` (and other `tests/api/test_<name>_*.py`)
- `frontend/src/tools/<name>/**`

For `shell` you may edit: `api/**`, `shared/**`, `tests/api/conftest.py`,
`tests/api/test_health.py`, `test_lifespan.py`, `test_cache_routes.py`,
`frontend/src/*` (not `frontend/src/tools/**`), `frontend/src/shared/**`,
`README.md`, `CONVENTIONS.md`, `ROADMAP.md`.

If a correct fix needs a change outside your scope (e.g. in `shared/`), do NOT
make it. Describe it in your report under "Needs attention".

## Step 0 — orient

1. Read `CONVENTIONS.md` (the rules every tool follows).
2. Read every source file in your scope. Understand what the tool does for its
   users (CETL staff) before writing anything.
3. Run the tool's backend tests (`tools/<name>` and `tests/api/test_<name>_*.py`)
   and record the baseline pass/fail counts.

## Step 1 — fix failing tests

For each failure, decide whether the **code** or the **test** is wrong:
- Code bug (e.g. crashes on valid input, wrong output): fix the code minimally,
  and add a regression test that would have caught it.
- Test is stale (code intentionally changed, test still expects old API): update
  the test to the current intended behavior. Check `git log -p` on the code
  file if the intent is unclear.
- Never delete an assertion, loosen it, or add `skip`/`xfail` just to get green.
  If you can't tell which side is right, leave it failing and report it.
- Jobs in route tests: use `wait_for_job(registry, job_id)` from
  `tests.api.conftest`, with the client fixture as `with TestClient(app) as c: yield c`.
  Never `asyncio.run(...)` on a job's `_task` (it lives on another event loop).

### Known cross-tool bugs — check for and fix these in your tool

- Frontend hook reads `data.value` on the SSE `result` event. The shared
  `JobRegistry` emits `emit("result", result=...)`, so the payload is
  `data.result`; with `data.value` the stats/summary never render. Fix to
  `data.result || {}` and make the hook's tests emit `{ result: ... }`.
- Frontend hook passes a 422 `detail` straight to the form error. Pydantic
  sends an array of `{msg, ...}` objects, which crashes React; join the `msg`s.
- Frontend rows fetch doesn't check `r.ok`; an error body becomes `rows` and
  crashes the table. Throw / go to the ERROR state instead.
- Per-item work (one course, one user) catches only `CanvasApiError`, or nothing,
  so one item's 403/5xx/timeout (`httpx.TransportError` after retries) fails the
  whole job. Per CONVENTIONS, report that item as failed (row or warning) and
  continue.
- Pydantic response models with non-optional `str` fields that Canvas can send
  as `null` (name, html_url, ...) make `/rows` return 500 for the whole run.

## Step 2 — more thorough tests

Add tests where coverage is thin. Priorities, highest first:
1. Business logic in `service.py` / domain modules: edge cases (empty input,
   missing fields, pagination boundaries, unicode/odd names), error paths
   (Canvas 4xx/5xx, `CanvasApiError`, timeouts), and output shape.
2. Orchestration: progress events emitted, partial failure handling, cancellation.
3. Routes: validation (422), unknown job (404), incomplete job (409), downloads
   (headers, content type, empty results), and any tool-specific endpoints.
4. Report builders (xlsx/csv): sheet names, headers, row content — actually open
   the generated file with openpyxl/csv and assert on it.

Rules: mock Canvas with the same fakes/fixtures the tool's existing tests use;
match existing test style and file layout (`tools/<name>/tests/unit/test_<module>.py`);
each test checks one behavior and has a name that says what. No snapshot dumps,
no tests that only assert a mock was called with what you just passed it.
Aim for meaningful coverage, not a line-count target.

Frontend (`frontend/src/tools/<name>/`): add Vitest + React Testing Library
tests as `<Component>.test.jsx` next to the component. Cover: the form renders,
validation/disabled states, submit calls the right `/api/<name>` endpoint with
the right body (mock `fetch`), progress/result/error states render. Hooks
(`use*.js`) get tests via `renderHook`. Keep them behavior-focused (query by
role/label text, not CSS classes).

## Step 3 — inline documentation

The audience is a **junior developer** reading the code to learn the workflow.

- **Every function gets a short blurb** — public, private (`_helper`), methods,
  nested functions, route handlers, React components, hooks, and test functions.
  1–3 plain-English sentences saying what it does and, where useful, where it
  sits in the workflow ("Called by the orchestrator after the term is resolved;
  publishes one course."). No `Args:` / `Returns:` / `Raises:` sections, no
  restating the type hints, no jargon without a word of explanation.
  - Python: a docstring. JS/JSX: a `/** ... */` block directly above.
  - Tests: one line saying the behavior being checked, e.g.
    `"""A 403 from Canvas marks the course FAILED without retrying."""`
- Each module gets a 1–3 sentence docstring/header comment on its role in the tool.
- Inside function bodies, keep comments rare: only a brief note for something
  surprising (a Canvas quirk, a workaround). Don't narrate what the code does.
- If an existing docstring is long and formal, leave it unless the sweep wrote it;
  docstrings the sweep writes must follow the blurb style above.
- Documentation edits must not change behavior — no renames or refactors in this step.

## Step 4 — `tools/<name>/README.md`

Write it for a CETL staff member or a new developer. Base every statement on
the code you read; don't invent features. Sections:

    # <Human-readable tool name>
    One-paragraph summary: what problem it solves, who runs it, when.
    ## Using it                — dashboard page path, form inputs, what the output looks like
    ## API                     — table of endpoints (method, path, purpose)
    ## Configuration           — env vars it reads (from config.py / settings), defaults
    ## How it works            — the pipeline in numbered steps; Canvas endpoints hit;
                                 whether it WRITES to Canvas (call this out prominently)
    ## Files                   — one line per module
    ## Testing                 — the commands to run its tests
    ## Known limitations / TODO

For `shell`, update `README.md` (setup, running backend + frontend, running all
tests, tool index linking each `tools/*/README.md`) and fix anything in
`CONVENTIONS.md` that contradicts the code.

## Step 5 — verify and report

Re-run the tool's backend tests and its frontend tests. Everything must pass
except failures you explicitly report. Then reply with exactly:

    ## <name> sweep
    Tests: before X passed / Y failed → after X passed / Y failed (backend); N frontend tests
    ### Fixed
    - <failure> — <root cause> — <code or test fix>
    ### Bugs found in product code
    - <file:line> — <what was wrong, user-visible impact>
    ### Tests added
    - <file> — <what's covered, one line>
    ### Docs
    - README written/updated; docstrings added to <files>
    ### Needs attention (out of scope or unresolved)
    - <item>
