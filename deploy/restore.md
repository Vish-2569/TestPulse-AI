# Restore a PostgreSQL backup

The archive is a gzip-wrapped PostgreSQL **custom** dump, not a SQL file. Only restore trusted
archives: a dump can execute SQL. Rehearse regularly. The procedure below was exercised on a
throwaway PostgreSQL 16.16 database with a marker row, including the two renames and a read-back.
It uses the production example's user and database (`testpulse`). Adjust both if you changed them.

## 1. Prepare

Log in as `ubuntu`. Keep the same Git revision, `.env` and PostgreSQL major version as the
backup initially. On a replacement server follow [setup](../docs/deploy.md) first. Ensure there's
space for both databases plus temporary files. Use Bash; stop at the first failure.

```bash
cd ~/testpulse-ai
set -o pipefail
prod() { docker compose -f docker-compose.yml -f deploy/docker-compose.prod.yml "$@"; }
backup=$HOME/testpulse-backups/testpulse-YYYYMMDDTHHMMSSZ.dump.gz  # select a real archive
gzip -t "$backup"
prod up -d --wait db
```

## 2. Restore to an empty, separate database

These commands leave the live database alone. If `createdb` reports that `testpulse_restore`
already exists, **stop** and investigate; do not restore on top of it. Check each exit status.

```bash
prod exec -T db createdb -U testpulse -T template0 testpulse_restore
gzip -dc "$backup" | prod exec -T db pg_restore -U testpulse -d testpulse_restore \
  --no-owner --no-acl --single-transaction --exit-on-error
prod exec -T db psql -X -v ON_ERROR_STOP=1 -U testpulse -d testpulse_restore \
  -c 'SELECT version_num FROM alembic_version;' -c 'SELECT count(*) FROM repositories;'
```

Compare the migration revision and repository count with the expected state. For a **drill**,
stop here and remove only the verified temporary database:
`prod exec -T db dropdb -U testpulse testpulse_restore`. Never run that cleanup during recovery.

## 3. Switch over during a maintenance window

Pause cron and incoming webhook deliveries. Stop writers; if recovering a running instance,
make a final safety backup with `bash deploy/backup.sh` before switching. Ensure there is no
`testpulse_previous` database and no other connections to either database. The transaction rolls
back both renames on error. Do not run migrations or restart traffic until it commits.

```bash
prod stop caddy web api worker
prod exec -T db psql -X -U testpulse -d postgres -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
ALTER DATABASE testpulse RENAME TO testpulse_previous;
ALTER DATABASE testpulse_restore RENAME TO testpulse;
COMMIT;
SQL
prod up -d --build --force-recreate --wait --wait-timeout 300
prod ps -a
```

This reruns migrations. Check HTTPS `/api/ready`, sign-in, repositories and recent runs. Re-enable
cron and webhooks and redeliver missed events. Keep `testpulse_previous` until recovery is confirmed.
To roll back, stop the same services, rename `testpulse` to `testpulse_failed` and
`testpulse_previous` to `testpulse` in the same transaction, then start the matching code version.
Writes since cutover won't be in the previous database. Never use `down -v` for a restore.
