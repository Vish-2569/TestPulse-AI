"""Rate limits, client IPs behind proxies, security headers, CORS, body limits and API docs."""

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.net import client_ip, is_https
from tests.conftest import TEST_ADMIN_PASSWORD

CSRF = {"X-TestPulse-CSRF": "1"}


# ------------------------------------------------------------------ rate limits


def test_login_is_limited_to_5_attempts_per_15_minutes(anon_client):
    for _ in range(5):
        assert (
            anon_client.post("/api/auth/login", json={"password": "x"}, headers=CSRF).status_code
            == 401
        )
    blocked = anon_client.post(
        "/api/auth/login", json={"password": TEST_ADMIN_PASSWORD}, headers=CSRF
    )
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["retry-after"]) <= 15 * 60
    assert blocked.json()["detail"].startswith("Too many requests. Try again in ")


def test_analysis_requests_are_limited_to_10_per_hour(client):
    for _ in range(10):
        assert client.post("/api/failure-groups/999999/analysis").status_code != 429
    blocked = client.post("/api/failure-groups/999999/analysis")
    assert blocked.status_code == 429
    assert 3500 <= int(blocked.headers["retry-after"]) <= 3600
    # Other API calls use their own bucket.
    assert client.get("/api/repos").status_code == 200


def test_other_api_calls_are_limited_per_minute_but_health_is_exempt(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "RATE_LIMIT_API_PER_MINUTE", 3)
    assert [anon_client.get("/api/repos").status_code for _ in range(4)] == [200, 200, 200, 429]
    assert anon_client.get("/api/health").status_code == 200


def scope(peer: str, headers: dict[str, str] | None = None, scheme: str = "http") -> dict:
    return {
        "type": "http",
        "scheme": scheme,
        "client": (peer, 1234),
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }


def test_forwarded_for_only_counts_from_trusted_proxies():
    spoofed = scope("203.0.113.9", {"X-Forwarded-For": "1.2.3.4"})
    assert client_ip(spoofed, "") == "203.0.113.9"
    assert client_ip(spoofed, "10.0.0.0/8") == "203.0.113.9"
    via_proxy = scope("10.0.0.5", {"X-Forwarded-For": "1.2.3.4, 198.51.100.7, 10.0.0.2"})
    # Right to left, skipping trusted hops: the address the proxy actually saw.
    assert client_ip(via_proxy, "10.0.0.0/8") == "198.51.100.7"
    assert client_ip(scope("10.0.0.5"), "10.0.0.0/8") == "10.0.0.5"
    assert client_ip(scope("10.0.0.5", {"X-Forwarded-For": "10.0.0.9"}), "10.0.0.0/8") == "10.0.0.9"


def test_rate_limits_are_per_client_behind_a_trusted_proxy(anon_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "RATE_LIMIT_API_PER_MINUTE", 1)
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "10.0.0.0/8")
    proxy = TestClient(app, client=("10.0.0.5", 50000))
    first = {"X-Forwarded-For": "198.51.100.1"}
    second = {"X-Forwarded-For": "198.51.100.2"}
    assert proxy.get("/api/repos", headers=first).status_code == 200
    assert proxy.get("/api/repos", headers=first).status_code == 429
    assert proxy.get("/api/repos", headers=second).status_code == 200
    # Not via a trusted proxy: the header is ignored, so changing it does not dodge the limit.
    direct = TestClient(app, client=("203.0.113.9", 50000))
    assert direct.get("/api/repos", headers=first).status_code == 200
    assert direct.get("/api/repos", headers=second).status_code == 429


# --------------------------------------------------------------------- headers


def test_security_headers_on_api_responses(anon_client):
    response = anon_client.get("/api/repos")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert "cache-control" not in response.headers
    assert anon_client.get("/api/auth/me").headers["cache-control"] == "no-store"
    # Also on errors produced by the security layer itself.
    assert anon_client.post("/api/repos/1/sync").headers["x-frame-options"] == "DENY"


def test_hsts_only_over_https(anon_client, monkeypatch):
    assert "strict-transport-security" not in anon_client.get("/api/repos").headers
    https = TestClient(app, base_url="https://testserver")
    assert (
        https.get("/api/repos").headers["strict-transport-security"].startswith("max-age=31536000")
    )
    assert is_https(scope("10.0.0.5", {"X-Forwarded-Proto": "https"}), "10.0.0.0/8")
    assert not is_https(scope("203.0.113.9", {"X-Forwarded-Proto": "https"}), "10.0.0.0/8")


# ------------------------------------------------------------------------ CORS


def test_cors_is_denied_for_unknown_origins(anon_client):
    response = anon_client.get("/api/repos", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
    preflight = anon_client.options(
        "/api/repos/1/sync",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert preflight.status_code == 403
    assert "access-control-allow-origin" not in preflight.headers


def test_cors_allows_configured_origins(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "ALLOWED_ORIGINS", "https://dash.example")
    preflight = anon_client.options(
        "/api/repos/1/sync",
        headers={"Origin": "https://dash.example", "Access-Control-Request-Method": "POST"},
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "https://dash.example"
    assert "X-TestPulse-CSRF" in preflight.headers["access-control-allow-headers"]
    response = anon_client.get("/api/repos", headers={"Origin": "https://dash.example"})
    assert response.headers["access-control-allow-origin"] == "https://dash.example"
    assert response.headers["access-control-allow-credentials"] == "true"


# ------------------------------------------------------------------ body limits


def test_bodies_over_1_mb_are_rejected(client):
    big = b"x" * (1_000_001)
    response = client.post("/api/repos", content=big, headers={"Content-Type": "application/json"})
    assert (response.status_code, response.json()) == (413, {"detail": "Request body too large"})

    def chunks():
        for _ in range(11):
            yield b"x" * 100_000

    streamed = client.post(
        "/api/repos", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert streamed.status_code == 413


def test_the_webhook_keeps_its_own_larger_limit(anon_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "WEBHOOK_SECRET", "webhook-test-secret")
    response = anon_client.post("/api/webhooks/github", content=b"x" * 2_000_000)
    assert response.status_code == 401  # reached the signature check, not the 1 MB limit
    monkeypatch.setattr(get_settings(), "WEBHOOK_MAX_BODY_BYTES", 1_500_000)
    assert anon_client.post("/api/webhooks/github", content=b"x" * 2_000_000).status_code == 413


# ------------------------------------------------------------------------ docs


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc"])
def test_docs_can_be_disabled(anon_client, monkeypatch, path):
    assert anon_client.get(path).status_code == 200
    monkeypatch.setattr(get_settings(), "DOCS_ENABLED", False)
    response = anon_client.get(path)
    assert response.status_code == 404
    assert response.headers["x-content-type-options"] == "nosniff"
