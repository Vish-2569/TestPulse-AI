# Running TestPulse with Docker

`docker-compose.yml` runs the whole app: PostgreSQL, a one-off migration, the API, the worker
and nginx serving the dashboard. The same file still gives you just the database for local
development.

## One-command start

```
cp .env.example .env          # then fill it in (see "Settings" below)
docker compose up -d --build --wait
```

Open http://127.0.0.1:8090 (or `WEB_PORT`). `--wait` returns once the database is healthy, the
migration has finished, the API is healthy and nginx is up. `--build` rebuilds the images after
you change the code. Without it, Compose reuses `testpulse-backend:local` and
`testpulse-web:local` as they are.

| Service | Image | What it does |
| --- | --- | --- |
| `db` | `postgres:16.16-trixie` | data in the `pgdata` volume |
| `migrate` | `testpulse-backend:local` | `alembic upgrade head`, then exits (restart `no`) |
| `api` | `testpulse-backend:local` | uvicorn on port 8000, **not published**: reached only through nginx |
| `worker` | `testpulse-backend:local` | `python -m app.worker` |
| `web` | `testpulse-web:local` | nginx on container port 8080: the built dashboard, and `/api/` proxied to `api:8000` |

The `api` and `worker` start only after `migrate` has finished successfully, and `web` waits until
the `api` is healthy. The API image's health check calls `/api/health` with Python, so the image
needs no curl.

## Database only (local development, as before)

```
docker compose up -d db
```

This starts only PostgreSQL on `127.0.0.1:${POSTGRES_PORT:-5433}`. Then run the API, worker and
Vite dev server on your machine as before. They use `DATABASE_URL` from `.env`
(`localhost:5433`).

The volume keeps its old name (`testpulse-ai_pgdata`), so existing local data is still there.
The full stack uses the same database, so `docker compose up` migrates it to the code's head
revision.

## Ports

Everything is published on 127.0.0.1 only, never on your network:

| Port | Service | Setting |
| --- | --- | --- |
| 8090 | dashboard and `/api/` (nginx) | `WEB_PORT` |
| 5433 | PostgreSQL, for local development tools | `POSTGRES_PORT` |

If another program already uses 8090, set `WEB_PORT` in `.env` (e.g. `WEB_PORT=8091`).
This changes only the host port. nginx still listens on 8080 inside the container.

The API and nginx share a separate `edge` network on `172.31.250.0/24`, and nginx's address there
is fixed at `172.31.250.10`. If that range clashes with one of your networks, set `EDGE_SUBNET` and
`WEB_EDGE_IP` together in `.env`.

## Settings

The backend services read `.env` through `env_file`. Compose also reads `.env` to fill in values
in `docker-compose.yml`. Nothing secret is built into an image: both `.dockerignore` files exclude
`.env*`, and CI checks that neither image contains a `.env` file.

- **`DATABASE_URL`** inside the containers is always `db:5432`, built from `POSTGRES_USER`,
  `POSTGRES_PASSWORD` and `POSTGRES_DB`. It overrides the `localhost:5433` value in `.env`, which
  stays correct for local development. Keep the password URL-safe (no `@`, `:`, `/`, `%`), or
  percent-encode it.
- **`GITHUB_TOKEN`** is required: the worker will not start without it.
- **`ADMIN_PASSWORD_HASH` / `SESSION_SECRET`** enable admin sign-in (docs/security.md). Create the
  hash with `python -m scripts.hash_password` in the backend virtualenv, or without Python on your
  machine:

  ```
  docker compose run --rm --no-deps api python -m scripts.hash_password
  ```

- **`COOKIE_SECURE`**: keep `true`. Browsers treat `http://127.0.0.1` and `http://localhost` as
  secure, so sign-in works there (checked with Chromium). Anywhere else, put HTTPS in front of nginx.
- **`TRUSTED_PROXIES`**: leave empty. Uvicorn runs with `--proxy-headers` and trusts
  `X-Forwarded-For` / `X-Forwarded-Proto` only from nginx's address (`FORWARDED_ALLOW_IPS`, set
  by Compose). A client cannot spoof its IP for the rate limits.
- **`DOCS_ENABLED`**: nginx does not proxy `/docs` or `/openapi.json`, so the API docs are not
  reachable through the dashboard port.

### Wrap values containing `$` in single quotes (ADMIN_PASSWORD_HASH!)

Compose replaces `$name` in `.env` values, including inside double quotes. An argon2 hash is full
of `$`:

```
ADMIN_PASSWORD_HASH=$argon2id$v=19$m=65536,t=3,p=4$c2Fsd...$aGFza...     # wrong: becomes "=19=65536,t=3,p=4"
ADMIN_PASSWORD_HASH="$argon2id$v=19$m=65536,t=3,p=4$c2Fsd...$aGFza..."   # wrong: same
ADMIN_PASSWORD_HASH='$argon2id$v=19$m=65536,t=3,p=4$c2Fsd...$aGFza...'   # right
```

The single-quoted form also works for local development (python-dotenv reads it literally). With a
corrupted hash, the API refuses to start with one line and never prints the hash:

```
ADMIN_PASSWORD_HASH is not a valid argon2id hash; in .env wrap it in single quotes (ADMIN_PASSWORD_HASH='$argon2id$...'), ...
```

Compose prints its own warnings first: "The "argon2id" variable is not set…". Those warnings name
pieces of the hash, which is another reason to quote it. The same rule applies to any other value
containing `$`, such as a password.

## How migrations run

`migrate` runs `alembic upgrade head` against `db` on every `docker compose up` and then exits. If
the database is already at head, it does nothing. If a migration fails, `api` and `worker` do not
start. `docker compose ps -a` then shows `migrate` with a non-zero exit code. To read why:

```
docker compose logs migrate
```

The API and worker also check the schema at startup (`SCHEMA_CHECK_ENABLED`), so they never run
against an older schema.

## Logs

```
docker compose logs -f api worker        # follow
docker compose logs --since 10m web      # nginx access and error log
```

Set `LOG_FORMAT=json` for one JSON object per line (docs/operations.md). Request IDs from the API
(`X-Request-ID`) also appear in the API's log lines.

## Updating, stopping, resetting

```
docker compose up -d --build --wait      # after pulling new code: rebuild, migrate, restart
docker compose down                      # stop and remove containers; data is kept
docker compose down -v                   # also delete the database volume: ALL DATA IS LOST
```

To reset only the data and keep the containers' configuration, run `docker compose down -v` and
then `docker compose up -d --wait`. This also resets the database used by local development,
because it is the same volume.

## Hardening

- Images: multi-stage builds. The backend runtime has no compiler, tests, dev dependencies or pip,
  and runs as uid 10001. nginx runs as uid 101. Base images are pinned to exact tags (Dependabot
  proposes updates).
- Containers (`api`, `worker`, `web`, and `migrate` too): read-only root filesystem with a tmpfs
  `/tmp`, all Linux capabilities dropped, `no-new-privileges`, and restart `unless-stopped` (except
  `migrate`).
- nginx sends the security headers and Content-Security-Policy from docs/security.md on every
  response. It also gzips, caches hashed assets for a year (`immutable`), and serves `index.html`
  with `no-cache`. Request bodies are limited to 1 MB, or 25 MB for `/api/webhooks/github`.

## Checks

```
python scripts/docker_smoke.py --web-url http://127.0.0.1:8090     # headers, health, non-root, no .env
cd frontend && npm run csp:check                                   # a browser finds no CSP violations
```

If you change `WEB_PORT`, pass the new URL to `--web-url` and set `CSP_BASE_URL` to the same
URL for `npm run csp:check`. Both default to `http://127.0.0.1:8090`. With
`CSP_ADMIN_PASSWORD` set, it also signs in first, so admin-only controls are checked too. The CI
`docker` job builds both images with layer caching, starts the stack with
`.github/docker-ci.env` (no real secrets, AI and admin disabled), runs both checks and scans the
images with Trivy. The job fails on CRITICAL vulnerabilities that have a fix, and always ends with
`docker compose down -v`.
