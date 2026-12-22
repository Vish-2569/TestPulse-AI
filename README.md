# TestPulse

TestPulse groups repeated GitHub Actions failures and shows when a failed test has also passed on the same commit.

**[Open the live dashboard](https://testpulse-vishruthi.duckdns.org)** · [Demo repository](https://github.com/Vish-2569/testpulse-demo)

Visitors have read-only access. Only the admin can change triage status or request a sync. The public demo uses rules for analysis.

## Screenshots and dashboard tour

Start with [a failed run](https://testpulse-vishruthi.duckdns.org/repos/1/runs/3). It failed on a known flaky test. Follow the test link to see the outcomes behind that verdict before deciding whether to rerun it.

| View | What to look for |
| --- | --- |
| [Overview](https://testpulse-vishruthi.duckdns.org/repos/1) | Compare the run trend with the most frequent failures. |
| [Failure group](https://testpulse-vishruthi.duckdns.org/repos/1/failures/1) | Read the evidence behind the category. The [local example](docs/images/README.md) also shows the optional AI panel. |
| [Flaky tests](https://testpulse-vishruthi.duckdns.org/repos/1/flaky) | Open the inventory sync test to inspect its history. |
| [Run detail](https://testpulse-vishruthi.duckdns.org/repos/1/runs/3) | Check the verdict against the individual failures. |


![Overview with the default-branch trend and top failure groups](docs/images/overview.png)

![Seeded failure group showing AI analysis, rule agreement and cited JUnit evidence](docs/images/failure-group-ai.png)

![Flaky tests ranked by flakiness in the demo repository](docs/images/flaky-tests.png)

![Run detail with a known flaky failure and a rerun suggestion](docs/images/run-detail.png)


## What it does

- Imports workflow runs, jobs and JUnit test reports from connected GitHub repositories.
- Groups repeated failures and links similar groups without merging their histories.
- Separates tests that switch between pass and fail from tests that keep failing.
- Shows whether a failed run contains new failures or only known flaky tests.
- Explains each group with rules and, optionally, a Gemini suggestion with cited evidence.
- Lets the admin resolve a group. A later run can reopen it if the failure returns.

## Architecture

```mermaid
flowchart TD
    Hook[GitHub webhook] --> Caddy[Caddy HTTPS]
    Browser[Browser] --> Caddy
    Caddy --> Nginx[nginx]
    Nginx -->|API requests| API[FastAPI]
    Nginx -->|Static files| UI[React dashboard]
    API --> Queue[(PostgreSQL job queue)]
    Queue --> Worker[Python worker]
    Worker --> GH[GitHub API and artifacts]
    GH --> Parse[Parse JUnit reports]
    Parse --> Score[Score flakiness]
    Parse --> Group[Group failures by fingerprint]
    GH -->|No failed test results| Logs[Failed job logs]
    Logs --> Group
    Group --> Rules[Save rules analysis]
    Rules -->|Optional| AI[Gemini]
    AI --> Validate[Validate response and citations]
    Validate -->|Usable answer| Data[(PostgreSQL results)]
    Validate -->|Rejected| Fallback[Use saved rules]
    Rules -->|AI off or unavailable| Fallback
    Fallback --> Data
    Score --> Data
    Group --> Data
    Data -->|Read queries| API
    API -->|JSON via nginx and Caddy| UI
```

The queue and results share a database. The worker does the processing; the browser never calls GitHub or Gemini for analysis. See [how a run travels through the system](docs/architecture.md) and the [decision records](docs/architecture.md#design-decisions).

## Tech stack

| Area | Tools |
| --- | --- |
| API and worker | Python, FastAPI, SQLAlchemy, Alembic |
| Storage and job queue | PostgreSQL |
| Dashboard | React, TypeScript, Vite, Tailwind CSS, TanStack Query |
| Analysis | JUnit XML, scikit-learn, deterministic rules, optional Gemini |
| Testing and delivery | pytest, Vitest, Playwright, GitHub Actions, Docker Compose |
| Hosting | AWS EC2, Ubuntu, Caddy, nginx |

## Engineering highlights

- **Replayable imports.** The API records the webhook delivery and queues a sync in the same transaction. A redelivery does not add another copy of the same work.
- **Failure similarity.** Clustering reached a pairwise F1 of **0.978** on **41** hand-written signatures. The threshold was chosen on that same set. This is not a held-out result. [Method and false matches](docs/clustering-evaluation.md)
- **Category evaluation.** Gemini matched an accepted label on **45 of 50** items; rules matched **43 of 50**. Of those items, **40** were curated. The remaining **10** came from **4** distinct real failures. This small sample does not establish that AI is better. [Evaluation and errors](docs/ai-evaluation.md)
- **Local test run.** **719** backend tests, **5** separate performance tests, **194** frontend tests and **26** browser tests passed. [Commands and output](docs/architecture.md#verification-notes)

## Quick start with Docker Compose

Install Docker with the Compose plugin. From a fresh checkout, copy the local settings template:

```sh
cp .env.example .env
```

Follow [Docker settings](docs/docker.md#settings) to configure read-only GitHub access for the worker. Admin sign-in is optional for viewing data but required to connect a repository. Keep local settings out of Git.

```sh
docker compose up -d --build --wait
docker compose ps
```

Open `localhost` in your browser using the host port shown for `web`. The migration service exits after applying the schema. An empty database has no demo history. To import runs, sign in as admin and use the authenticated `POST /api/repos` endpoint with the repository owner and name. For sample data without a GitHub connection, use the [isolated browser tests](docs/e2e-testing.md).

## Testing

Run each block from the repository root in its own shell. Use a virtual environment at `backend/.venv` and activate it first. The backend tests need Docker for PostgreSQL. CI uses Python 3.12 and Node.js 24.

**Backend**

```sh
cd backend
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m pytest -q -m perf
```

**Frontend**

```sh
cd frontend
npm ci
npm run test:ci
```

**End to end** — install both sets of dependencies above first. Playwright starts the API and Vite and seeds a separate test database. Never point these tests at production.

```sh
docker compose up -d db
cd frontend
npx playwright install chromium
npm run e2e
```

See [E2E setup and test cases](docs/e2e-testing.md) for prerequisites and debugging.

| [CI job](.github/workflows/ci.yml) | Checks |
| --- | --- |
| `backend` | Lint, fresh migrations, backend tests and performance tests |
| `frontend` | Lint, types, unit tests and production build |
| `security` | Repository history scan and dependency audits |
| `e2e` | Chromium against the real API and PostgreSQL |
| `api-contract` | Regenerated OpenAPI schema and TypeScript types match Git |
| `docker` | Image builds, nginx, stack health, smoke tests, browser security policy and Trivy |
| `production-config` | ShellCheck, merged Compose ports and Caddy configuration |
| `production-build` | Build both application images for Linux on AMD64 and ARM64 without publishing |
| [CodeQL `analyze`](.github/workflows/codeql.yml) | Separate workflow for Python and JavaScript/TypeScript analysis |

## Security

Dashboard reads and API reads are public. A signed admin session protects changes. The API checks request origins and CSRF headers. GitHub deliveries use signature verification instead of a browser session. Failure excerpts go through redaction, but public reports are not a safe place for private CI data. [Security model and controls](docs/security.md)

## Deployment

The demo runs on an AWS EC2 `t3.micro` instance. Caddy serves HTTPS and forwards requests to nginx. nginx serves React and proxies API requests. PostgreSQL and the API do not publish host ports in production. See the [deployment guide](docs/deploy.md), [operations notes](docs/operations.md) and [restore procedure](deploy/restore.md).

## Project structure

| Directory | Contents |
| --- | --- |
| [backend/app](backend/app/) | API routes, worker, queue, ingestion, scoring and analysis |
| [backend/alembic](backend/alembic/) | Database migrations |
| [backend/tests](backend/tests/) | Backend tests and evaluation fixtures |
| [frontend/src](frontend/src/) | Dashboard pages, API bindings and component tests |
| [frontend/e2e](frontend/e2e/) | Browser tests and isolated setup |
| [deploy](deploy/) | Production override, proxy configuration, setup and backups |
| [docs](docs/) | Architecture, decisions, evaluations and operating guides |

## Limitations and future work

- Mixed outcomes can reflect different runner environments, not a random test failure. Compare variants separately before recommending a rerun.
- Missing JUnit reports limit test-level diagnosis. Job logs can help, but they may expire.
- Similar messages can refer to different dependencies. Evaluate clustering and AI on new, independently labelled failures before changing thresholds.
- The demo has a single admin and a single host. Private teams would need read permissions, per-user roles and a recovery plan for host failure.

## License

MIT. See LICENSE.
