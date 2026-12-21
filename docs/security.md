# Security

TestPulse is a dashboard over CI data. **Reads are public; every state-changing action needs an
admin session.** This page lists what we defend against, how, and which test proves it.

## Threat model

| Threat | Control | Proof |
| --- | --- | --- |
| **Anonymous writes** (resolving groups, deleting repos, triggering syncs) | Deny by default: every non-GET/HEAD/OPTIONS route under `/api` needs an admin session (`AdminGuardMiddleware`), except an explicit allowlist: login, logout and the GitHub webhook. A new endpoint is protected without extra code. | `tests/test_security_auth.py::test_every_mutating_route_is_protected_or_allowlisted` walks `app.routes`; `e2e/admin.spec.ts` |
| **Password guessing** | argon2id hash (argon2-cffi), generic `401 Invalid credentials`, 5 login attempts per 15 min per IP, failed attempts logged without the password. | `test_a_wrong_password_gets_a_generic_401_and_no_cookie`, `test_the_password_is_never_logged_or_echoed`, `test_login_is_limited_to_5_attempts_per_15_minutes` |
| **Session theft or forgery** | HttpOnly, `SameSite=Strict`, `Secure` cookie (plain HTTP only on localhost), HMAC-signed with `SESSION_SECRET`, expires after `SESSION_MAX_AGE_HOURS` (8). Bound to the password hash: changing the password ends all sessions. Nothing about it is readable from JavaScript or kept in browser storage. | `test_sign_in_sets_a_hardened_session_cookie`, `test_sessions_expire`, `test_tampered_or_foreign_cookies_are_rejected`, `test_insecure_cookies_only_on_localhost` |
| **CSRF** | `SameSite=Strict` plus a required `X-TestPulse-CSRF: 1` header on every mutating request (cross-site forms cannot set custom headers; a cross-origin script would need a CORS preflight, which is refused). Requests with a foreign `Origin` are rejected. | `test_signed_in_with_csrf_header_works`, `test_cross_origin_writes_are_blocked_even_when_signed_in`, `test_cors_is_denied_for_unknown_origins`, `e2e/admin.spec.ts` |
| **AI cost abuse** (re-analysis calls Gemini) | Admin only, 10 `POST …/analysis` per hour per IP, plus the existing daily AI call budget (`AI_MAX_CALLS_PER_DAY`). | `test_analysis_requests_are_limited_to_10_per_hour`, route walk |
| **Request floods / large bodies** | 300 API requests per minute per IP (429 with `Retry-After`); bodies over 1 MB rejected with 413 (the webhook keeps its own 25 MB limit). | `test_other_api_calls_are_limited_per_minute_but_health_is_exempt`, `test_bodies_over_1_mb_are_rejected`, `test_the_webhook_keeps_its_own_larger_limit` |
| **IP spoofing to dodge limits** | `X-Forwarded-For` is only trusted when the direct peer is in `TRUSTED_PROXIES` (default none), read right to left skipping trusted hops. | `test_forwarded_for_only_counts_from_trusted_proxies`, `test_rate_limits_are_per_client_behind_a_trusted_proxy` |
| **Webhook spoofing** | HMAC-SHA256 signature check with `WEBHOOK_SECRET` (fails closed when unset); allowlisted from the session/CSRF guard because GitHub's servers cannot send them. | `tests/test_webhook_security.py`, `test_the_webhook_needs_no_session_or_csrf` |
| **XSS from CI logs or AI output** | Every log line, failure message and AI answer is rendered as React text, never as HTML (no `dangerouslySetInnerHTML`, no markdown). API responses carry `X-Content-Type-Options: nosniff`. The CSP below adds a second layer in Step 3. | `frontend/src/pages/failures/failures.test.tsx` (XSS strings render as text), `e2e/security.spec.ts` (no injected `img`/`script`, no dialog) |
| **Clickjacking, leaking referrers, powerful APIs** | `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` disabling camera, microphone and geolocation, HSTS over HTTPS, `Cache-Control: no-store` on `/api/auth/*`. | `test_security_headers_on_api_responses`, `test_hsts_only_over_https` |
| **Secrets in the repo, logs or responses** | Secrets live only in `.env` (git-ignored); the admin password is stored only as an argon2id hash; `scripts/hash_password.py` never echoes it; startup messages name settings but never print values; 422 responses never echo submitted values; 500 responses never include tracebacks; gitleaks scans the whole git history in CI. | `test_messages_name_settings_but_never_show_values`, `tests/test_hash_password.py`, `test_the_password_is_never_logged_or_echoed`, `test_a_500_returns_the_request_id_and_never_a_traceback`, CI `security` job |
| **Vulnerable dependencies** | pip-audit (fails on any known vulnerability) and `npm audit --audit-level=high` in CI; Dependabot weekly for pip, npm and GitHub Actions; CodeQL for Python and JavaScript/TypeScript; ruff's flake8-bandit (`S`) rules on backend code. | CI `security` job, `.github/workflows/codeql.yml`, `.github/dependabot.yml` |
| **Exposed API docs** | `DOCS_ENABLED=false` in production hides `/docs`, `/redoc` and `/openapi.json`. | `test_docs_can_be_disabled` |

## Setting up the admin account

```bash
cd backend
python -m scripts.hash_password            # asks twice, prints only the argon2id hash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # a SESSION_SECRET
```

Put both in `.env` (`ADMIN_PASSWORD_HASH=…`, `SESSION_SECRET=…`) and restart the API. Without
`ADMIN_PASSWORD_HASH` the server is read-only: sign-in is disabled and every write returns
`403 Admin actions are disabled on this server`. That is the safe default for a public demo.

| Setting | Default | Notes |
| --- | --- | --- |
| `ADMIN_PASSWORD_HASH` | unset (read-only) | argon2id only; the API refuses to start with any other format |
| `SESSION_SECRET` | unset | required, at least 32 characters, when a hash is set |
| `SESSION_MAX_AGE_HOURS` | 8 | |
| `COOKIE_SECURE` | true | `false` only for plain-HTTP development; sign-in then works only on localhost / 127.0.0.1 |
| `TRUSTED_PROXIES` | empty | IPs/CIDRs of your reverse proxy, e.g. `172.18.0.0/16` |
| `ALLOWED_ORIGINS` | empty | extra origins allowed cross-origin; the dashboard itself is same-origin through the proxy |
| `DOCS_ENABLED` | true | set `false` in production |
| `RATE_LIMIT_LOGIN_PER_15_MIN` / `RATE_LIMIT_ANALYSIS_PER_HOUR` / `RATE_LIMIT_API_PER_MINUTE` | 5 / 10 / 300 | per client IP |

**Rate limits are per API instance** (in memory). With N instances behind a load balancer a
client can make up to N times as many requests, and a restart resets the counters. A shared store
(e.g. Redis) would be needed for global limits. The development proxy (Vite) does not add
`X-Forwarded-For`, so locally every browser counts as 127.0.0.1.

Sessions are stateless: "Sign out" deletes the cookie in that browser. To end every session at
once, change the admin password (or `SESSION_SECRET`).

## Content Security Policy for the static frontend (Step 3)

The API already sends its headers. The built dashboard will be served by nginx in Step 3 with:

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; upgrade-insecure-requests
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Cross-Origin-Opener-Policy: same-origin
Strict-Transport-Security: max-age=31536000; includeSubDomains   (HTTPS only)
```

Why it fits: Vite builds plain script and CSS files with no inline `<script>` and no `eval`.
React applies `style={…}` through the DOM style API, which `style-src 'self'` does not block.
The dashboard only calls its own `/api` (`connect-src 'self'`). The policy should be checked
in Step 3 with the browser console and an E2E run against the nginx image.
