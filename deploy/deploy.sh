#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# Do not source .env or let shell variables take precedence over the checked file.
python3 deploy/check_env.py >/dev/null
echo 'Updating the checkout (fast-forward only)...'
git pull --ff-only --quiet >/dev/null 2>&1 || {
    echo 'Fast-forward pull failed. Check the branch, remote and working tree.' >&2
    exit 1
}
domain=$(python3 deploy/check_env.py)
compose=(env -i PATH="$PATH" HOME="$HOME" docker compose --env-file .env
         -f docker-compose.yml -f deploy/docker-compose.prod.yml)
# Compose diagnostics may quote interpolated values. Never stream them or a rendered config.
"${compose[@]}" config --quiet 2>/dev/null || {
    echo 'Invalid production Compose settings. Check .env and the Compose version.' >&2
    exit 1
}
echo 'Building, migrating and waiting for healthy API and web containers...'
# Recreate to pick up even bind-mounted config changes after a Git rename.
if ! "${compose[@]}" up -d --build --force-recreate --wait --wait-timeout 300 >/dev/null 2>&1; then
    echo 'Deployment failed. Inspect service state and logs privately (docs/deploy.md).' >&2
    "${compose[@]}" ps -a --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null || true
    exit 1
fi
"${compose[@]}" ps -a --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null
echo "Stack started: https://$domain (allow time for certificate issuance)"
