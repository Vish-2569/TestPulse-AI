"""Security middleware for the API (pure ASGI, settings read per request).

Order, outermost first (see app.main): request context, security headers, CORS, rate limit,
body limit, admin guard.
"""

import json
from http.cookies import SimpleCookie

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth import CSRF_HEADER, DISABLED, SESSION_COOKIE, admin_enabled, read_session
from app.config import get_settings
from app.net import client_ip, is_https
from app.ratelimit import limiter, rule_for

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Mutating routes that do not need an admin session. Everything else under /api does.
ALLOWLIST = {
    ("POST", "/api/auth/login"),  # how a session is obtained (rate limited)
    ("POST", "/api/auth/logout"),  # only deletes the caller's own cookie
    ("POST", "/api/webhooks/github"),  # authenticated by the HMAC signature instead
}
# Called by GitHub's servers: no browser, so no CSRF header and no Origin to check.
NO_CSRF = {("POST", "/api/webhooks/github")}
DOCS_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def header(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


async def send_json(send: Send, status: int, body: dict, headers: dict | None = None) -> None:
    payload = json.dumps(body).encode()
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw += [
        (k.lower().encode("latin-1"), str(v).encode("latin-1")) for k, v in (headers or {}).items()
    ]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})


def _origin_of_request(scope: Scope) -> str | None:
    host = header(scope, "host")
    return f"{scope.get('scheme', 'http')}://{host}" if host else None


def allowed_origins() -> set[str]:
    return {o.strip().rstrip("/") for o in get_settings().ALLOWED_ORIGINS.split(",") if o.strip()}


def origin_allowed(scope: Scope, origin: str) -> bool:
    """Same origin (as the browser sees it through the dev proxy) or explicitly allowed."""
    return (
        origin.rstrip("/") == _origin_of_request(scope) or origin.rstrip("/") in allowed_origins()
    )


def _route_key(scope: Scope) -> tuple[str, str]:
    return scope["method"], scope["path"].rstrip("/") or "/"


class AdminGuardMiddleware:
    """Deny by default: any non-GET/HEAD/OPTIONS /api request needs an admin session and the
    CSRF header, unless it is on the explicit ALLOWLIST."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or not scope["path"].startswith("/api/")
        ):
            await self.app(scope, receive, send)
            return
        key = _route_key(scope)
        if key in NO_CSRF:
            await self.app(scope, receive, send)
            return
        origin = header(scope, "origin")
        if origin and not origin_allowed(scope, origin):
            await send_json(send, 403, {"detail": "Cross-origin request blocked"})
            return
        if key not in ALLOWLIST:
            settings = get_settings()
            if not admin_enabled(settings):
                await send_json(send, 403, {"detail": DISABLED})
                return
            cookies = SimpleCookie(header(scope, "cookie") or "")
            token = cookies[SESSION_COOKIE].value if SESSION_COOKIE in cookies else None
            if read_session(settings, token) is None:
                await send_json(send, 401, {"detail": "Sign in as admin to do this"})
                return
        # Cross-site forms cannot set custom headers, and a cross-origin script would need a
        # preflight that CORS refuses: requiring this header blocks CSRF.
        if header(scope, CSRF_HEADER) != "1":
            await send_json(send, 403, {"detail": "Missing CSRF header (X-TestPulse-CSRF: 1)"})
            return
        await self.app(scope, receive, send)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] != "OPTIONS":
            settings = get_settings()
            rule = rule_for(scope["method"], scope["path"], settings)
            if rule is not None:
                wait = limiter.hit(rule, client_ip(scope, settings.TRUSTED_PROXIES))
                if wait is not None:
                    await send_json(
                        send,
                        429,
                        {"detail": f"Too many requests. Try again in {wait} seconds."},
                        {"Retry-After": wait},
                    )
                    return
        await self.app(scope, receive, send)


class BodyLimitMiddleware:
    """1 MB for normal API routes; the GitHub webhook keeps its own larger limit.

    A declared Content-Length is checked up front. A streamed body is counted as it arrives:
    once over the limit, this middleware answers 413 itself, tells the endpoint the client went
    away, and drops whatever the endpoint tries to send afterwards.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        webhook = _route_key(scope) == ("POST", "/api/webhooks/github")
        limit = settings.WEBHOOK_MAX_BODY_BYTES if webhook else settings.MAX_BODY_BYTES
        declared = header(scope, "content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            await send_json(send, 413, {"detail": "Request body too large"})
            return
        received = 0
        started = False
        rejected = False

        async def limited_receive() -> Message:
            nonlocal received, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    rejected = True
                    if not started:
                        await send_json(send, 413, {"detail": "Request body too large"})
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if rejected:
                return  # the 413 has been sent
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not rejected:
                raise


class CorsMiddleware:
    """Deny by default: only ALLOWED_ORIGINS get CORS headers; unknown preflights get 403."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        origin = header(scope, "origin") if scope["type"] == "http" else None
        if not origin or origin.rstrip("/") == _origin_of_request(scope):
            await self.app(scope, receive, send)
            return
        allowed = origin.rstrip("/") in allowed_origins()
        preflight = scope["method"] == "OPTIONS" and header(scope, "access-control-request-method")
        if preflight:
            if not allowed:
                await send_json(send, 403, {"detail": "Origin not allowed"})
                return
            await send_json(
                send,
                200,
                {},
                {
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE",
                    "Access-Control-Allow-Headers": "Content-Type, X-TestPulse-CSRF, X-Request-ID",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                },
            )
            return

        async def with_cors(message: Message) -> None:
            if message["type"] == "http.response.start" and allowed:
                headers = list(message.get("headers", []))
                headers += [
                    (b"access-control-allow-origin", origin.encode("latin-1")),
                    (b"access-control-allow-credentials", b"true"),
                    (b"access-control-expose-headers", b"X-Request-ID, Retry-After"),
                    (b"vary", b"Origin"),
                ]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, with_cors)


BASE_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]


class SecurityHeadersMiddleware:
    """Hardening headers on every response; no-store for auth; HSTS only over HTTPS. Also hides
    the API docs when DOCS_ENABLED is false."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        extra = list(BASE_HEADERS)
        if scope["path"].startswith("/api/auth/"):
            extra.append((b"cache-control", b"no-store"))
        if is_https(scope, settings.TRUSTED_PROXIES):
            extra.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                names = {name for name, _ in extra}
                kept = [(k, v) for k, v in message.get("headers", []) if k.lower() not in names]
                message = {**message, "headers": kept + extra}
            await send(message)

        if not settings.DOCS_ENABLED and scope["path"] in DOCS_PATHS:
            await send_json(with_headers, 404, {"detail": "Not Found"})
            return
        await self.app(scope, receive, with_headers)
