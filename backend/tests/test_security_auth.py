"""Admin sign-in, sessions, CSRF and deny-by-default protection of every mutating route."""

import logging
import re
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.auth import CSRF_HEADER, DISABLED, SESSION_COOKIE, create_session
from app.config import get_settings
from app.main import app
from app.security import ALLOWLIST, SAFE_METHODS
from tests.conftest import TEST_ADMIN_PASSWORD

LOGIN = "/api/auth/login"
CSRF = {"X-TestPulse-CSRF": "1"}


@pytest.fixture
def https_client(anon_client) -> TestClient:
    """A browser on HTTPS: Secure cookies round-trip (dependency overrides come from anon_client)."""
    return TestClient(app, base_url="https://testserver")


def sign_in(client: TestClient, password: str = TEST_ADMIN_PASSWORD):
    return client.post(LOGIN, json={"password": password}, headers=CSRF)


def set_cookie_header(response) -> str:
    return response.headers.get("set-cookie", "")


# ----------------------------------------------------------------------- sign-in


def test_sign_in_sets_a_hardened_session_cookie(https_client):
    response = sign_in(https_client)
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True and body["admin_enabled"] is True
    cookie = set_cookie_header(response)
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age=28800", "expires="):
        assert flag.lower() in cookie.lower()
    assert response.headers["cache-control"] == "no-store"
    me = https_client.get("/api/auth/me").json()
    assert me["authenticated"] is True and me["expires_at"] == body["expires_at"]


def test_a_wrong_password_gets_a_generic_401_and_no_cookie(https_client):
    response = sign_in(https_client, "not-the-password")
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid credentials"}
    assert "set-cookie" not in response.headers
    assert https_client.get("/api/auth/me").json()["authenticated"] is False


def test_the_password_is_never_logged_or_echoed(https_client, caplog):
    caplog.set_level(logging.DEBUG)
    wrong = "wrong-password-should-not-appear"
    sign_in(https_client, wrong)
    sign_in(https_client)
    # A malformed body must not be reflected in the 422 either.
    invalid = https_client.post(LOGIN, json={"password": {"nested": wrong}}, headers=CSRF)
    assert invalid.status_code == 422 and wrong not in invalid.text
    logged = caplog.text + " ".join(str(record.args) for record in caplog.records)
    assert wrong not in logged and TEST_ADMIN_PASSWORD not in logged
    assert "Failed admin sign-in" in caplog.text


def test_sessions_expire(https_client, app_clock):
    assert sign_in(https_client).status_code == 200
    app_clock.now += timedelta(hours=get_settings().SESSION_MAX_AGE_HOURS, seconds=1)
    assert https_client.get("/api/auth/me").json()["authenticated"] is False
    response = https_client.post("/api/repos/1/sync", headers=CSRF)
    assert response.status_code == 401


def test_tampered_or_foreign_cookies_are_rejected(anon_client, monkeypatch):
    token, _ = create_session(get_settings())
    body, _, signature = token.partition(".")
    for forged in (f"{body}.{signature[:-2]}AA", f"{body[:-2]}AA.{signature}", "garbage"):
        anon_client.cookies.set(SESSION_COOKIE, forged)
        assert anon_client.post("/api/repos/1/sync", headers=CSRF).status_code == 401
    # Changing the admin password ends existing sessions.
    anon_client.cookies.set(SESSION_COOKIE, token)
    monkeypatch.setattr(
        get_settings(), "ADMIN_PASSWORD_HASH", get_settings().ADMIN_PASSWORD_HASH + "x"
    )
    assert anon_client.get("/api/auth/me").json()["authenticated"] is False


def test_logout_clears_the_cookie(https_client):
    sign_in(https_client)
    response = https_client.post("/api/auth/logout", headers=CSRF)
    assert response.status_code == 200 and response.json()["authenticated"] is False
    assert "max-age=0" in set_cookie_header(response).lower()
    assert https_client.get("/api/auth/me").json()["authenticated"] is False


def test_without_an_admin_hash_the_server_is_read_only(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "ADMIN_PASSWORD_HASH", None)
    assert sign_in(anon_client).status_code == 403
    assert sign_in(anon_client).json() == {"detail": DISABLED}
    assert anon_client.get("/api/auth/me").json() == {
        "authenticated": False,
        "expires_at": None,
        "admin_enabled": False,
    }
    response = anon_client.patch("/api/failure-groups/1", json={"status": "resolved"}, headers=CSRF)
    assert (response.status_code, response.json()) == (403, {"detail": DISABLED})


def test_insecure_cookies_only_on_localhost(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "COOKIE_SECURE", False)
    remote = sign_in(anon_client)  # host "testserver"
    assert remote.status_code == 403
    local = TestClient(app, base_url="http://localhost")
    response = sign_in(local)
    assert response.status_code == 200
    assert "secure" not in set_cookie_header(response).lower()


# --------------------------------------------------- deny by default for writes


def all_routes() -> list[tuple[str, set[str]]]:
    """(path, methods) of every route, including those of included routers (which this FastAPI
    version keeps as nested router objects in app.routes)."""
    found = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            found.append((route.path, set(route.methods)))
        elif hasattr(route, "effective_route_contexts"):
            found += [
                (ctx.path, set(ctx.methods or ())) for ctx in route.effective_route_contexts()
            ]
    return found


def mutating_routes() -> list[tuple[str, str]]:
    return sorted(
        (method, path)
        for path, methods in all_routes()
        if path.startswith("/api/")
        for method in methods - SAFE_METHODS
    )


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def test_the_allowlist_only_names_routes_that_exist():
    assert ALLOWLIST <= set(mutating_routes())
    # Sanity check of the walk itself: it sees reads too.
    assert any(path == "/api/repos/{repo_id}/runs" for path, _ in all_routes())


def test_every_mutating_route_is_protected_or_allowlisted(anon_client, client):
    """Walks app.routes: a new state-changing endpoint is protected without any extra code."""
    unprotected = [route for route in mutating_routes() if route not in ALLOWLIST]
    assert len(unprotected) >= 6  # connect, delete, sync, recompute, analysis, status
    session = client.cookies.get(SESSION_COOKIE)
    for method, path in unprotected:
        url = concrete(path)
        client.cookies.clear()
        response = client.request(method, url, json={}, headers=CSRF)
        assert response.status_code == 401, f"{method} {path} is not protected"
        client.cookies.set(SESSION_COOKIE, session)
        client.headers.pop(CSRF_HEADER, None)
        response = client.request(method, url, json={})
        assert response.status_code == 403, f"{method} {path} accepts requests without CSRF"
        assert "CSRF" in response.json()["detail"]
        client.headers[CSRF_HEADER] = "1"


def test_signed_in_with_csrf_header_works(client, monkeypatch):
    response = client.patch("/api/failure-groups/999999", json={"status": "resolved"})
    assert response.status_code == 404  # reached the endpoint
    client.headers.pop(CSRF_HEADER)
    blocked = client.patch("/api/failure-groups/999999", json={"status": "resolved"})
    assert blocked.status_code == 403
    assert blocked.json() == {"detail": "Missing CSRF header (X-TestPulse-CSRF: 1)"}


def test_cross_origin_writes_are_blocked_even_when_signed_in(client):
    response = client.post("/api/repos/1/sync", headers={"Origin": "https://evil.example"})
    assert (response.status_code, response.json()) == (
        403,
        {"detail": "Cross-origin request blocked"},
    )
    same_origin = client.post("/api/repos/999999/sync", headers={"Origin": "http://testserver"})
    assert same_origin.status_code == 404


def test_reads_stay_public(anon_client):
    for path in ("/api/repos", "/api/health", "/api/auth/me"):
        assert anon_client.get(path).status_code == 200


def test_the_webhook_needs_no_session_or_csrf(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "WEBHOOK_SECRET", "webhook-test-secret")
    response = anon_client.post("/api/webhooks/github", content=b"{}")
    # Rejected by its own HMAC check, not by the admin guard.
    assert response.status_code == 401
    assert "signature" in response.json()["detail"].lower()
