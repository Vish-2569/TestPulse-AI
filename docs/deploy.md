# TestPulse on one Ubuntu 24.04 EC2 instance

This is a single-server setup, not high availability. **The dashboard and read APIs are public.**
Admin login protects writes, not the contents of CI reports, logs or test evidence. Only connect
repositories whose data may be public. Otherwise put the service behind private access first.
The local [Docker workflow](docker.md) still uses the base file alone.

## 1. Prepare AWS and DNS

1. Choose Ubuntu Server 24.04 LTS, amd64 or arm64, at least 2 GiB RAM and enough encrypted EBS
   space for images, database, swap and backups. Reserve a stable public IPv4 address. Allow
   outbound DNS and HTTPS (packages, registries, certificate authorities, GitHub and optional AI).
2. In the **Security Group** allow inbound TCP 22 **only from your admin IP**, TCP 80 and 443
   from the internet. No database, API, Vite, nginx or Docker socket ports. Docker publishing can
   bypass UFW, so the Security Group is the primary firewall. No UDP/443 or IPv6 is required.
3. Point a DNS **A** record at the instance. Do not add an AAAA record, CDN, proxy or load balancer
   for this configuration. Wait for DNS before first start. Reserve `192.168.240.0/28` and
   `192.168.241.0/28` for Docker; they must not overlap existing network routes.
4. Caddy is the only published container. TCP 80 is for automatic certificate validation and
   redirects; TCP 443 serves HTTPS, HSTS and compression. Certificates and state persist in
   `caddy_data` and `caddy_config`. PostgreSQL uses `pgdata`. Never run `docker compose down -v`.

## 2. Prepare the host once

SSH on port 22 as `ubuntu`, using a key. Keep the current session open. Use a read-only deploy
key for a private checkout; never embed credentials in a Git URL. If Git is missing, install it
with `sudo apt-get update && sudo apt-get install -y git`.

```bash
cd ~
git clone https://github.com/Vish-2569/TestPulse-AI.git testpulse-ai
cd ~/testpulse-ai
sudo --preserve-env=SSH_CONNECTION bash deploy/setup-server.sh
```

The script checks the session and SSH listener, upgrades Ubuntu, enables unattended security
updates, configures UFW, a persistent 2 GiB swap file, cron and Docker's official repository.
It refuses unexpected firewall rules or a different-sized swap file rather than deleting them.
Review any conflict manually. `ubuntu` gains root-equivalent Docker group privileges. **Verify a
second SSH login** before closing the first. Reboot if prompted. In the new login check
`docker compose version` (2.24.4+ for merge tags), `sudo ufw status` and `swapon --show`.

## 3. Create the production settings

Use a dedicated checkout, never a development `.env`. Run as `ubuntu`, not root. Do this once:

```bash
cd ~/testpulse-ai
umask 077
test ! -e .env && install -m 600 deploy/.env.production.example .env
```

Edit `.env` privately. Use one literal assignment per line; no shell commands, spaces, inline
comments or quotes except the single quotes around the hash. Don't source this file, enable shell
tracing, commit it, paste it into logs or run a rendered `docker compose config` with real values.
Keep a separate, encrypted recovery copy. Use the template's database name and user.

- `DOMAIN`: bare lowercase public hostname only (no scheme, path or port). Replace all markers.
- Generate **three independent 64-character random hex strings** in a password manager for
  `POSTGRES_PASSWORD`, `SESSION_SECRET` and `WEBHOOK_SECRET`. No URL encoding is needed for hex.
- Create a fine-grained `GITHUB_TOKEN` limited to selected repositories with **Actions: Read**
  and **Metadata: Read**. Give it an expiration and no write permissions. Use a separate key for Git.
- Leave the two proxy IP settings equal, secure cookies on, API docs off, JSON logging on,
  allowed origins empty and schema checks on. Keep AI off and Gemini fields empty unless approved
  to send CI evidence externally. If enabled, supply both Gemini settings and keep the daily cap small.
- Generate the admin hash interactively, not in a command argument. The following uses the backend
  image with no application environment and captures the hash directly into `.env`. Use a unique
  password of at least 12 characters. If generation fails, correct it before continuing.

```bash
docker build -t testpulse-backend:local backend
python3 - <<'PY'
from getpass import getpass
from pathlib import Path
import subprocess

path = Path('.env')
marker = "ADMIN_PASSWORD_HASH='REPLACE_ARGON2ID_HASH'"
settings = path.read_text()
if settings.count(marker) != 1:
    raise SystemExit('Expected the initial admin hash marker')
password = getpass('Admin password: ')
if len(password) < 12 or getpass('Repeat password: ') != password:
    raise SystemExit('Passwords must match and be at least 12 characters')
result = subprocess.run(['docker', 'run', '--rm', '-i', '--network', 'none',
                         'testpulse-backend:local', 'python', '-m', 'scripts.hash_password'],
                        input=(password + '\n') * 2, capture_output=True, text=True, check=True)
value = result.stdout.strip()
if not value.startswith('$argon2id$'):
    raise SystemExit('Hash generation failed')
path.write_text(settings.replace(marker, f"ADMIN_PASSWORD_HASH='{value}'"))
PY
```

## 4. Start and verify

Run from the checkout in a clean login shell without exported Compose or app overrides. Use this
`prod` helper for **all** manual commands (redefine it in each new shell). Never start the base
file alone on this server: that would restore development port bindings.

```bash
cd ~/testpulse-ai
prod() { docker compose -f docker-compose.yml -f deploy/docker-compose.prod.yml "$@"; }
bash deploy/deploy.sh
prod ps -a
```

The script checks `.env`, fast-forwards the tracked branch, rechecks settings, builds, recreates
containers, migrates and waits for database, API and web health. `migrate` should exit 0; the five
long-running services should stay up. Caddy obtains and renews certificates automatically. Allow a
few minutes for the first certificate, then substitute your real hostname below:

```bash
site=pulse.your-domain.tld
curl -sSI "http://$site/"                    # redirect to https
curl -fsSI "https://$site/"                  # HTTP 200 and Strict-Transport-Security
curl -fsS "https://$site/api/ready"          # ready, including worker heartbeat
```

Sign in through the dashboard. To add repositories, use the authenticated `POST /api/repos`
with `owner` and `name` (same-origin admin session and `X-TestPulse-CSRF: 1`). For instant
updates configure GitHub Settings → Webhooks: `https://YOUR_HOST/api/webhooks/github`, JSON,
SSL verification on, the matching webhook secret and Workflow runs / Workflow jobs events.
Expect a successful ping. Never put a secret in the URL.

## 5. Verify client IP and HTTPS forwarding

Caddy discards caller-supplied forwarding headers. nginx accepts the visitor IP and scheme only
from Caddy (`192.168.241.2`) on the dedicated ingress bridge. It sends one verified address to
Uvicorn, which accepts forwarding only from nginx (`192.168.240.10` on the edge bridge).
`FORWARDED_ALLOW_IPS` and `TRUSTED_PROXIES` both identify only nginx. The HTTPS scheme is required
for same-origin checks. Do not broaden these addresses or add a proxy in front without revisiting trust.

From a different machine with a known public egress IP, set `site` as above and make **one**
intentionally invalid login (uses one login attempt). No real password or cookie is needed:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "https://$site/api/auth/login" \
  -H "Origin: https://$site" -H 'X-TestPulse-CSRF: 1' -H 'Content-Type: application/json' \
  -H 'X-Forwarded-For: 203.0.113.77' -H 'X-Forwarded-Proto: http' -d '{"password":""}'
```

Expect **401**, not 403 (scheme or Origin mismatch). On the server run
`prod logs --since 2m api | grep 'Failed admin sign-in from'`. The address must be the real
client egress IP, **not** the supplied test address or a Docker bridge IP. This is the same
client-IP function used by the rate limiter. Stop and investigate any mismatch.

## 6. Back up and rehearse recovery

Run `bash deploy/backup.sh` once as `ubuntu`. It writes a permissions-restricted compressed
custom dump under `/home/ubuntu/testpulse-backups`, outside the checkout. Only after success does
it prune matching dumps at least seven days old. The job is locked against overlapping runs.
Add to **ubuntu's** `crontab -e` for 02:15 daily (server time):

```cron
15 2 * * * /bin/bash /home/ubuntu/testpulse-ai/deploy/backup.sh >>/home/ubuntu/testpulse-backups/cron.log 2>&1
```

Monitor failures and archive age. Copy backups off the instance to encrypted, access-controlled
storage with retention. A disk failure destroys local backups too. Dumps contain database data,
not `.env`, PostgreSQL roles or Caddy's certificates. Rehearse [restore](../deploy/restore.md)
regularly and before major upgrades.

## 7. Update, observe and troubleshoot

1. Check CI for the commit to be deployed (including both architecture builds). Record `git rev-parse HEAD`.
2. Schedule brief downtime. Run `bash deploy/backup.sh` and confirm success **before**
   `bash deploy/deploy.sh`. Recheck health and HTTPS. The script recreates services, not volumes.
   Never assume a previous app version can read a newer database schema; restore a matching backup if needed.
3. Use `prod ps -a`, `prod logs --tail 100 migrate`, `prod logs --since 10m api worker` or
   `prod logs -f caddy web` privately. Don't share raw logs. Docker rotates three 10 MiB files per
   service. For TLS failures check DNS, public 80/443 and Caddy logs. For migration failures fix the
   cause before retrying. For build failures inspect the image builds separately without printing `.env`.
4. Check `docker stats --no-stream`, `free -h` and `df -h`. Limits are a starting budget, not
   reserved RAM. Builds and migrations can use swap. Increase instance size for sustained pressure,
   large artifacts or OOM kills. Apply OS reboots and tested image updates in maintenance windows.

## 8. Rotate secrets

- Back up first. Prepare replacements privately, update `.env`, rerun `bash deploy/deploy.sh` and
  verify the integration before revoking old GitHub/Gemini credentials. For webhooks update both
  ends together; redeliver missed deliveries. Rotate the session secret or admin hash to invalidate
  existing logins. To regenerate the hash, replace just that line with the template marker and repeat step 3.
- `POSTGRES_PASSWORD` does **not** change an existing role automatically. Stop writers with
  `prod stop caddy web api worker`, then run `prod exec db psql -X -U testpulse -d postgres`.
  Use `\password testpulse` at the prompt, enter the new random hex value twice, then `\q`.
  Update `.env` to match before redeploying. Never put a password in SQL history or a command line.
- For a compromised host, rebuild on a clean instance, restore a trusted backup and rotate all secrets.
