# Operations

How to tell whether TestPulse is healthy, and what its logs and startup messages mean.

## Health vs readiness

| Endpoint | Question it answers | Touches the database | Status codes |
| --- | --- | --- | --- |
| `GET /api/health` | Is the API process alive? (liveness) | No | always `200` `{"status": "ok", "version": "…"}` |
| `GET /api/ready` | Can this instance serve real data right now? (readiness) | Yes, with a 2 s statement limit | `200` ready (`ok` or `degraded`), `503` not ready |

Use `/api/health` for "restart the process if it is dead" probes: it stays `200` while
Postgres is down, so a database outage never causes API restart loops. Use `/api/ready` to decide
whether to send traffic or to show a warning.

`/api/ready` returns a per-check breakdown (also on `503`):

```json
{
  "ready": true,
  "status": "degraded",
  "checks": {
    "database": "ok",
    "schema": "ok",
    "worker": {"status": "stale", "last_seen_at": "2026-12-21T06:40:12Z", "age_seconds": 412.3,
               "worker_id": "…", "hostname": "laptop", "pid": 4242, "stopped": false},
    "queue": {"queued": 3, "running": 1, "failed": 2, "oldest_queued_age_seconds": 95.0}
  }
}
```

- `database`: `ok` or `unreachable`.
- `schema`: `ok`, `outdated` (run `alembic upgrade head`) or `unknown` (database unreachable).
- `worker.status`: `ok`, `stale` (no heartbeat for `WORKER_STALE_SECONDS`, or the worker stopped),
  `never_seen` (no worker ever ran against this database) or `unknown` (not checked because the
  database or schema check failed).
- `queue`: for information only; a long queue does not make the API "not ready".

`ready` and the status code depend only on what this API instance needs to serve requests:

| Database | Schema | Worker | HTTP | `ready` | `status` |
| --- | --- | --- | --- | --- | --- |
| ok | ok | ok | 200 | true | `ok` |
| ok | ok | stale, stopped or never seen | 200 | true | `degraded` |
| unreachable, or schema outdated | | (not checked) | 503 | false | `not_ready` |

**Why the worker does not affect readiness.** Readiness tells a load balancer or orchestrator
whether to send traffic to *this* API instance. The worker is a separate process: when it is
down, the API still answers every request correctly (the data just stops getting fresher).
Returning 503 would pull healthy API instances out of rotation because of an unrelated
component, turning a stale-data problem into a full outage. So a worker problem is reported as
`status: "degraded"` with 200, and the details stay in `checks.worker` for dashboards and alerts.
Alert on `status == "degraded"` (or `checks.worker.status != "ok"`) separately if you want to be
paged when the worker stops.

The dashboard polls `/api/ready` every 30 s. The header shows **API online** (`ok`), **API
degraded** (`degraded`: serving, but the worker is not checking in; hover for the reason), **API
not ready** (503: database unreachable or schema outdated; hover for the reason) or **API
offline** (no answer). When the worker is stale or has never been seen, a dismissible banner
says so and how to start it (`python -m app.worker`).

## Worker heartbeat and shutdown

Each worker process writes a row in `worker_heartbeats` (worker id, hostname, pid, started_at,
last_seen_at, stopped_at). A background thread refreshes `last_seen_at` every
`WORKER_HEARTBEAT_SECONDS` (15 s), including while idle and during long jobs. Times use the
database clock, like the job queue.

Stopping the worker:

- **Ctrl+C or SIGTERM once:** the worker finishes the job it is running, starts no new one,
  marks itself stopped (`stopped_at`) and exits with code 0.
- **Ctrl+C a second time:** it stops at once. The interrupted job goes back to the queue
  (`queued`, its attempt not counted, `last_error` says it was interrupted), so no job is left
  in `running`.
- **A crash or `kill -9`:** no clean stop is recorded. Readiness reports the worker `stale`
  after `WORKER_STALE_SECONDS`, and the job it held is requeued by the next worker's stale-claim
  recovery (jobs locked for more than 15 minutes).

## Startup checks (API and worker)

Each problem is one log line and the process exits with a non-zero code (no traceback):

| Problem | Message |
| --- | --- |
| Postgres unreachable for `DB_STARTUP_WAIT_SECONDS` (default 20; retried with backoff 0.5 s, 1 s, 2 s … 5 s) | `Cannot reach PostgreSQL at localhost:5433. Is Docker running? Start it with: docker compose up -d` |
| Postgres reachable but refuses the login | `Cannot connect to PostgreSQL at localhost:5433: password authentication failed …` (no retry) |
| Migrations not applied (`SCHEMA_CHECK_ENABLED=true`, the default) | `Database schema is out of date (db: X, code: Y). Run: alembic upgrade head` |
| `AI_ENABLED=true` without `GEMINI_API_KEY` or `GEMINI_MODEL` | `AI_ENABLED=true but GEMINI_MODEL is not set. Set them in .env, or set AI_ENABLED=false.` |
| Worker without `GITHUB_TOKEN` | `GITHUB_TOKEN is not set. The worker needs it …` (the API still starts) |
| API without `WEBHOOK_SECRET` | warning only: webhooks are disabled (they fail closed); runs still arrive through the periodic sync |

Messages name settings but never print their values, and show the database host and port but
never the password. Tests and the E2E server set `SCHEMA_CHECK_ENABLED=false` because they
migrate their own databases.

## Database connections

- `pool_pre_ping`: a pooled connection is checked before use and replaced if it died, so the API
  and worker recover by themselves after Postgres restarts (no restart needed).
- `DB_CONNECT_TIMEOUT_SECONDS` (5): bounds a connection attempt to a host that does not answer.
- `DB_STATEMENT_TIMEOUT_SECONDS` (30): API requests only. The worker is exempt because its jobs
  legitimately wait on row and advisory locks (for example the AI budget lock held during a
  Gemini call).

## Logs and request IDs

Every API request gets a request ID: a valid incoming `X-Request-ID` header (letters, digits,
`.`, `_`, `-`, at most 128 characters) is reused, anything else is replaced by a new one. The ID
is returned in the `X-Request-ID` response header and appears on every log line written while
handling that request.

One access line per request: method, path (never the query string, which may hold tokens),
status, duration in ms, request ID. Uvicorn's own access log is turned off to avoid duplicates.

`LOG_FORMAT=text` (default):

```
2026-12-21 12:25:42,107 INFO app.access [demo-ready-1] GET /api/ready 200 74.3ms
```

`LOG_FORMAT=json`, one object per line, for log collectors:

```json
{"time": "2026-12-21T06:55:42.107+00:00", "level": "INFO", "logger": "app.access", "message": "GET /api/ready 200 74.3ms", "request_id": "demo-ready-1", "method": "GET", "path": "/api/ready", "status": 200, "duration_ms": 74.3}
```

Unhandled errors return `500 {"detail": "Internal server error", "request_id": "…"}`, never a
traceback. The full traceback is logged (logger `app.errors`) with the same request ID. The
dashboard's error panels show "Request ID: …" with a copy button, so a report can be matched to
the log line.
