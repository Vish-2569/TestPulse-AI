#!/usr/bin/env bash
# Run as ubuntu. No secrets in command arguments, cron output or the archive name.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
dir="$HOME/testpulse-backups"
mkdir -p "$dir"
chmod 700 "$dir"
exec 9>"$dir/.lock"
flock -n 9 || { echo 'Backup already running.' >&2; exit 1; }
archive="$dir/testpulse-$(date -u +%Y%m%dT%H%M%SZ).dump.gz"
partial=$(mktemp "$dir/.partial.XXXXXXXX")
trap 'rm -f "$partial"' EXIT
# POSTGRES_* expands inside the db container, not in cron's environment.
# shellcheck disable=SC2016
if ! env -i PATH="$PATH" HOME="$HOME" docker compose --env-file .env \
    -f docker-compose.yml -f deploy/docker-compose.prod.yml exec -T db \
    sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -Z0 --no-acl' \
    2>/dev/null | gzip -c >"$partial"; then
    echo 'Database dump failed. Existing backups retained.' >&2
    exit 1
fi
gzip -t "$partial"
mv "$partial" "$archive"
find "$dir" -type f -name 'testpulse-????????T??????Z.dump.gz' -mmin +10079 -delete
echo "Backup complete: $archive"
