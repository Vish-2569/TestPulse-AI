[![CI](https://github.com/Vish-2569/TestPulse-AI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Vish-2569/TestPulse-AI/actions/workflows/ci.yml)

# TestPulse

CI failure triage and flaky-test detection for GitHub Actions.

Work in progress.

## Quick start (Docker)

```
cp .env.example .env                 # fill in GITHUB_TOKEN; see docs/docker.md
docker compose up -d --build --wait
```

Then open http://127.0.0.1:8090. This starts PostgreSQL, runs the migrations, and starts the API,
the worker and nginx serving the dashboard. Set `WEB_PORT` in `.env` to override the host port.
If you set `ADMIN_PASSWORD_HASH`, wrap it in **single quotes** in `.env`.

## Local development

```
docker compose up -d db              # only PostgreSQL, on 127.0.0.1:5433
```

Then run the API (`uvicorn app.main:app`), the worker (`python -m app.worker`) and the Vite dev
server (`npm run dev`) on your machine.

With PostgreSQL running, `npm run e2e` in `frontend/` starts its own API on `127.0.0.1:8011`
and dashboard on `127.0.0.1:3011` by default. See the [E2E guide](docs/e2e-testing.md) for
prerequisites and the optional `E2E_API_PORT` and `E2E_WEB_PORT` overrides.

Docs: [Docker](docs/docker.md) · [Operations](docs/operations.md) ·
[Security](docs/security.md) · [E2E tests](docs/e2e-testing.md)
