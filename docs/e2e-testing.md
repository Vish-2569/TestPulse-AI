# End-to-end tests (Playwright)

Browser tests that drive the real dashboard against the real FastAPI backend and a real
PostgreSQL database. They complement the Vitest suite (components with mocked API) and the
pytest suite (API and services).

## Run locally

```bash
cd frontend
npm run e2e            # headless Chromium: seeds the database, starts both servers, runs every spec
npm run e2e:ui         # Playwright UI mode (watch, time-travel debugging)
npm run e2e:report     # open the last HTML report
```

Prerequisites, once:

- the Postgres you use for development is running (the dev `DATABASE_URL` in `.env`);
- backend dependencies are installed in `backend/.venv` (or set `E2E_PYTHON` to a Python that has them);
- `npx playwright install chromium` in `frontend/`.

That is all: `npm run e2e` resets and seeds the E2E database (`globalSetup`), starts the API
(`python -m scripts.e2e_server`) on 127.0.0.1:8011 and Vite on 127.0.0.1:3011 (proxying `/api`
to 8011), and stops both afterwards. Servers are never reused, so a stale server pointing at
another database cannot be picked up by mistake.

Optional environment variables (set in the shell that runs Playwright, not in the root `.env`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `E2E_DATABASE_URL` | dev `DATABASE_URL` with `_e2e` appended to the database name | The E2E database; its name must end with `_e2e` |
| `E2E_API_PORT` | `8011` | Port of the E2E API (use another one if 8011 is taken) |
| `E2E_WEB_PORT` | `3011` | Port of the E2E Vite server |
| `E2E_PYTHON` | `backend/.venv` Python, else `python` | Python used for the seed and the API |

Run one spec: `npx playwright test e2e/triage.spec.ts`. Re-seed by hand:
`python -m scripts.seed_e2e` in `backend/`.

If port 8011 is taken (Playwright stops with "is already used"), pick another one, e.g.
`E2E_API_PORT=8012 npm run e2e` (PowerShell: `$env:E2E_API_PORT='8012'; npm run e2e`).

Only one E2E run can use the database at a time. Every run re-seeds it, so a run holds a
PostgreSQL advisory lock on the E2E database from the seed until the end (`scripts/e2e_lock.py`,
`seed_e2e --hold` from the global setup). A second run fails at once with "Another E2E run is
in progress". The lock goes with the holding connection, so it is released when a run ends,
fails or is killed.

## Why E2E uses its own database

The specs change data (resolve and reopen a group) and expect exact numbers (open groups,
success rate, verdicts). Running them against the development database would modify real data
and give results that depend on whatever was synced last. So:

- E2E always uses a separate database (`testpulse_e2e` by default, on the same server);
- `seed_e2e` refuses to run unless the database name ends with `_e2e`, drops and recreates its
  schema, applies all migrations (`alembic upgrade head`) and loads a fixed scenario;
- the API for E2E runs with `AI_ENABLED=false` (no Gemini calls), the startup schema check off,
  and no GitHub token (no GitHub calls).
- a test-only admin account exists only in the E2E environment (`scripts/e2e_env.py`): the password
  is fixed and also in `e2e/support/seed.ts`, its argon2id hash and the session secret are
  generated at startup, cookies are non-Secure (plain HTTP on 127.0.0.1) and rate limits are raised
  so one machine can run the whole suite;
- no worker runs in E2E: the seed records one worker heartbeat and `seed_e2e --hold` refreshes
  it every 15 s for the whole run, so the "worker stale" banner never shows and the header says
  "API online". The E2E API logs only warnings and errors (no per-request access lines).

## The seed scenario (`backend/scripts/seed_e2e.py`)

Repository `acme/shop-e2e` (default branch `main`), workflow `CI`, two variants (`py3.11`,
`py3.12`), five tests. Times are relative to the database clock (newest run 6 hours ago), so the
overview's 7/14/30-day windows always contain the same runs.

| Run | Branch | Result | What it is for |
| --- | --- | --- | --- |
| #1, #3, #6, #9 | main | success | passing runs (#9 is "the passing run") |
| #2 | main | failure | `test_discount_can_be_changed` fails on both variants; its group is later **resolved** |
| #4 | main | failure | flaky test fails on py3.11 |
| #5 (attempt 1 / attempt 2) | main | failure / success | same commit fails then passes: **same-commit evidence** |
| #7 | main | failure | `No module named 'babel'` (new group) + the flaky test |
| #8 | main | failure | only the flaky test fails: **known-flaky-only run** (amber verdict) |
| #10 | `scenario/checkout-rounding` (PR) | failure | a **new failure** on a branch (red verdict); its message contains the XSS strings |
| #11 | `scenario/docs-refresh` | success | second scenario branch |

Grouping, flaky scoring and the rules categoriser run through the real pipeline
(`process_run_failures`, `score_repository`, `analyze_group` with AI off). The result:

- 4 failure groups: 3 open (flaky timeout, babel, receipt preview) and 1 resolved (discount);
- 1 flaky test (`tests.test_inventory::test_inventory_sync_is_flaky`) with four mixed commits;
- rules rows for every group, plus two stored AI answers for the current (E2E) model:
  - receipt preview: **verified**, `test_assertion`, agrees with the rules;
  - babel: **weak** with the warning `ungrounded_reference:requirements-dev.txt`;
- one failure whose message, AI summary and evidence contain `<img src=x onerror=alert(1)>`
  and `<script>alert(1)</script>`.

Overview (14 days): success rate 50% (5 of 10 runs on main), 3 open groups (3 new), 1 flaky
test, median duration 1m 55s.

## What each spec covers (`frontend/e2e/`)

| Spec | Covers |
| --- | --- |
| `overview.spec.ts` | KPI tiles show the seeded values; the 7/14/30-day switch updates the URL and the numbers; the top failure group opens its detail page |
| `triage.spec.ts` | known-flaky-only run: amber verdict, "Known flaky" label; new-failure branch run: red verdict, "New" badge, its group shows the analysis, JUnit-labelled evidence lines and "AI and rules agree" |
| `resolve.spec.ts` | signs in as admin first; Cancel sends no request; resolve via the confirm dialog → "Resolved" → Overview shows N−1 without a reload; Reopen → N again (an `afterEach` reopens the group if the test fails half-way) |
| `weak.spec.ts` | a weak AI answer shows "Check before acting" and the translated `ungrounded_reference` warning |
| `flaky.spec.ts` | "Why it's marked Flaky" sentences; one history row per variant; squares link to the expected GitHub run URLs (asserted, not followed); "See failure group" works |
| `filters.spec.ts` | search "babel" narrows the list; Resolved tab; Clear filters; filters survive a reload; Back restores the previous filters |
| `admin.spec.ts` | signed out: no Resolve button and a direct PATCH gets 401; signed in: buttons and API work; no CSRF header: 403; sign out removes the buttons; a wrong password gets the generic error |
| `security.spec.ts` | the XSS strings render as visible text on the overview, list, detail and run pages; no `img[src=x]`, `[onerror]` or injected `<script>`; any browser dialog fails the test |
| `resilience.spec.ts` | API calls aborted: error state with Retry and "API offline"; API back: Retry recovers the page |
| `a11y.spec.ts` | axe-core (WCAG 2.0/2.1 A and AA) on the overview, failures, a failure detail, the flaky test and a run page: no serious or critical violations (any found are printed) |
| `responsive.spec.ts` | at 375×800 the same pages have no horizontal scroll and the nav tabs work |
| `keyboard.spec.ts` | Tab reaches the nav tabs, Enter navigates, the active tab has `aria-current="page"` |

Conventions: role, label and text locators (`getByRole`, `getByLabel`, `getByText`);
`data-testid` only for the verdict icon, which is decorative and has no accessible name;
web-first assertions only (no `waitForTimeout` or fixed sleeps); `e2e/support/testpulse.ts`
is a small page-object helper for navigation only; `e2e/support/seed.ts` names the seeded
values the specs rely on (keep it in sync with the seed).

## CI

The `e2e` job runs after `backend` and `frontend`. It uses a Postgres 16 service, installs
backend and frontend dependencies (pip and npm caches), restores Chromium from a cache keyed by
the Playwright version (`npx playwright install --with-deps chromium` on a miss), and runs
`npm run e2e` with 2 retries (traces are recorded on the first retry). The JUnit file is always
uploaded as `test-results-e2e`; the HTML report and traces only when the job fails.
