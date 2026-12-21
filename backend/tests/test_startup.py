"""Settings validation, waiting for PostgreSQL at startup, and recovery after a restart."""

import socket

import pytest
from argon2 import PasswordHasher
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.db import build_engine
from app.startup import StartupError, validate_settings, wait_for_database

SECRETS = {
    "GEMINI_API_KEY": "AIza-not-a-real-key-123456",
    "GITHUB_TOKEN": "ghp_notarealtoken0000000000000000000000",
    "WEBHOOK_SECRET": "whsec-not-real-987654",
    "ADMIN_PASSWORD_HASH": "$argon2id$v=19$m=65536,t=3,p=4$bm90LWEtc2FsdA$bm90LWEtcmVhbC1oYXNo",
    "SESSION_SECRET": "session-secret-not-real-" + "x" * 24,
}


def settings(**overrides) -> Settings:
    values = {"AI_ENABLED": False, "GEMINI_MODEL": None, **SECRETS, **overrides}
    return Settings(_env_file=None, **values)


def assert_no_secret(message: str) -> None:
    for value in SECRETS.values():
        assert value not in message


# --------------------------------------------------------------------- settings


def test_valid_settings_start_both_roles():
    assert validate_settings(settings(), "api") == []
    assert validate_settings(settings(), "worker") == []


@pytest.mark.parametrize(
    ("overrides", "missing"),
    [
        ({"GEMINI_MODEL": None}, "GEMINI_MODEL is not set"),
        ({"GEMINI_MODEL": "gemini-x", "GEMINI_API_KEY": None}, "GEMINI_API_KEY is not set"),
        ({"GEMINI_API_KEY": "  "}, "GEMINI_API_KEY and GEMINI_MODEL are not set"),
    ],
)
def test_ai_enabled_needs_key_and_model(overrides, missing):
    for role in ("api", "worker"):
        with pytest.raises(StartupError) as error:
            validate_settings(settings(AI_ENABLED=True, **overrides), role)
        assert missing in str(error.value)
        assert "AI_ENABLED=false" in str(error.value)
        assert_no_secret(str(error.value))


def test_the_worker_needs_a_github_token_but_the_api_does_not():
    without_token = settings(GITHUB_TOKEN=None)
    with pytest.raises(StartupError, match="GITHUB_TOKEN is not set") as error:
        validate_settings(without_token, "worker")
    assert_no_secret(str(error.value))
    assert validate_settings(without_token, "api") == []


def test_a_missing_webhook_secret_is_a_warning_for_the_api():
    warnings = validate_settings(settings(WEBHOOK_SECRET=None), "api")
    expected = (
        "WEBHOOK_SECRET is not set: GitHub webhooks are disabled (deliveries are rejected). "
        "Runs still arrive through the periodic sync."
    )
    assert warnings == [expected]
    assert validate_settings(settings(WEBHOOK_SECRET=None), "worker") == []


def test_messages_name_settings_but_never_show_values():
    with pytest.raises(StartupError) as error:
        validate_settings(settings(AI_ENABLED=True, GEMINI_MODEL=None, GITHUB_TOKEN=""), "worker")
    message = str(error.value)
    assert "GEMINI_MODEL" in message and "GITHUB_TOKEN" in message
    assert_no_secret(message)


# ------------------------------------------------------------- database at startup


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class RefusingEngine:
    """Fails like a stopped Postgres, instantly (a real refused connect takes ~2 s on Windows)."""

    def __init__(self, url: str) -> None:
        self.url = make_url(url)
        self.attempts = 0

    def connect(self):
        self.attempts += 1
        raise OperationalError("connect", {}, Exception("Connection refused"))


def test_waiting_backs_off_then_gives_up_with_one_clear_line():
    engine = RefusingEngine("postgresql+psycopg://testpulse:hunter2-secret@localhost:5433/x")
    clock = FakeClock()
    with pytest.raises(StartupError) as error:
        wait_for_database(engine, 20, sleep=clock.sleep, clock=clock)
    assert str(error.value) == (
        "Cannot reach PostgreSQL at localhost:5433. Is Docker running? "
        "Start it with: docker compose up -d"
    )
    assert "hunter2" not in str(error.value)
    # Backoff: 0.5, 1, 2, 4, then capped at 5 s, stopping at the 20 s deadline.
    assert clock.sleeps == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0, 2.5]
    assert sum(clock.sleeps) == 20
    assert engine.attempts == 8


def test_a_real_closed_port_is_recognised_as_unreachable():
    port = closed_port()
    engine = create_engine(f"postgresql+psycopg://u:hunter2-secret@127.0.0.1:{port}/x")
    with pytest.raises(StartupError) as error:
        wait_for_database(engine, 0)
    assert str(error.value) == (
        f"Cannot reach PostgreSQL at 127.0.0.1:{port}. Is Docker running? "
        "Start it with: docker compose up -d"
    )


def test_a_reachable_database_needs_one_attempt(test_engine):
    assert wait_for_database(test_engine, 20) == 1


def test_a_wrong_password_fails_at_once_without_showing_it(test_engine):
    url = test_engine.url.set(password="wrong-password-123")
    engine = create_engine(url)
    clock = FakeClock()
    with pytest.raises(StartupError) as error:
        wait_for_database(engine, 20, sleep=clock.sleep, clock=clock)
    assert clock.sleeps == []
    assert str(error.value).startswith(f"Cannot connect to PostgreSQL at {url.host}:{url.port}:")
    assert "password authentication failed" in str(error.value)
    assert "wrong-password-123" not in str(error.value)


# ----------------------------------------------------- recovery after a restart


def test_the_pool_replaces_connections_killed_by_a_postgres_restart(test_engine):
    engine = build_engine(test_engine.url.render_as_string(hide_password=False))
    try:
        with engine.connect() as connection:
            pid = connection.scalar(text("SELECT pg_backend_pid()"))
        # The connection is back in the pool. Kill it, as a Postgres restart would.
        with test_engine.connect() as admin:
            assert admin.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        # pool_pre_ping notices the dead connection and opens a new one: no error, no restart.
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT pg_backend_pid()")) != pid
    finally:
        engine.dispose()


# ------------------------------------------------------------------ admin settings


def test_no_admin_hash_is_a_warning_and_the_server_is_read_only():
    warnings = validate_settings(settings(ADMIN_PASSWORD_HASH=None), "api")
    assert warnings == [
        "ADMIN_PASSWORD_HASH is not set: admin actions are disabled (read-only server)."
    ]


@pytest.mark.parametrize("secret", [None, "", "too-short"])
def test_an_admin_hash_needs_a_session_secret(secret):
    with pytest.raises(StartupError, match="SESSION_SECRET must be set") as error:
        validate_settings(settings(SESSION_SECRET=secret), "api")
    assert_no_secret(str(error.value))


INVALID_HASH_MESSAGE = (
    "ADMIN_PASSWORD_HASH is not a valid argon2id hash; in .env wrap it in single quotes "
    "(ADMIN_PASSWORD_HASH='$argon2id$...'), because Docker Compose replaces \"$name\" in "
    "unquoted values. Create a hash with: python -m scripts.hash_password"
)


@pytest.mark.parametrize(
    "bad_hash",
    [
        # What Docker Compose passes on for an unquoted or double-quoted hash in .env: every
        # "$name" is replaced by an (unset) variable, leaving only this.
        pytest.param("=19=65536,t=3,p=4", id="compose-interpolated"),
        pytest.param("$2b$12$bcrypt-not-accepted", id="bcrypt"),
        pytest.param("$argon2i$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA", id="argon2i-not-id"),
        pytest.param("$argon2id$v=19$m=65536,t=3,p=4$c2FsdA", id="truncated"),
        pytest.param("'$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA'", id="literal-quotes"),
    ],
)
def test_an_invalid_admin_hash_stops_the_api_with_a_clear_message(bad_hash):
    with pytest.raises(StartupError) as error:
        validate_settings(settings(ADMIN_PASSWORD_HASH=bad_hash), "api")
    assert str(error.value) == INVALID_HASH_MESSAGE
    assert bad_hash not in str(error.value)


def test_a_real_argon2id_hash_is_accepted_and_never_printed(caplog):
    real_hash = PasswordHasher().hash("a-password-used-only-here")
    assert validate_settings(settings(ADMIN_PASSWORD_HASH=real_hash), "api") == []
    assert real_hash not in caplog.text


def test_a_single_quoted_hash_in_env_is_read_literally(tmp_path, monkeypatch):
    """The documented .env form works for local development too (python-dotenv)."""
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)  # the environment would win
    real_hash = PasswordHasher().hash("a-password-used-only-here")
    env_file = tmp_path / ".env"
    env_file.write_text(f"ADMIN_PASSWORD_HASH='{real_hash}'\n", encoding="utf-8")
    loaded = Settings(_env_file=env_file)
    assert loaded.ADMIN_PASSWORD_HASH == real_hash
    assert validate_settings(settings(ADMIN_PASSWORD_HASH=loaded.ADMIN_PASSWORD_HASH), "api") == []


def test_insecure_cookies_are_a_warning():
    expected = (
        "COOKIE_SECURE=false: the session cookie may travel over plain HTTP. "
        "Sign-in is only allowed on localhost in this mode."
    )
    assert validate_settings(settings(COOKIE_SECURE=False), "api") == [expected]
