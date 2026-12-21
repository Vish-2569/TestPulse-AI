"""Startup checks shared by the API and the worker.

Each problem becomes one clear log line and a non-zero exit, never a traceback. Messages name
settings but never print their values, and show the database host and port, never the password.
"""

import logging
import re
import time
from collections.abc import Callable
from typing import Literal

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.db_errors import is_unreachable, unreachable_message
from app.schema_check import SchemaOutdated, check_schema

logger = logging.getLogger(__name__)
Role = Literal["api", "worker"]

# PHC string format of an argon2id hash: $argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>
# (salt and hash in unpadded base64).
ARGON2ID_HASH = re.compile(
    r"\$argon2id\$v=\d+\$m=\d+,t=\d+,p=\d+\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+",
)
INVALID_ADMIN_HASH = (
    "ADMIN_PASSWORD_HASH is not a valid argon2id hash; in .env wrap it in single quotes "
    "(ADMIN_PASSWORD_HASH='$argon2id$...'), because Docker Compose replaces \"$name\" in "
    "unquoted values. Create a hash with: python -m scripts.hash_password"
)


def is_argon2id_hash(value: str) -> bool:
    return ARGON2ID_HASH.fullmatch(value) is not None


class StartupError(RuntimeError):
    """A problem that stops the process; str() is the line to show."""


def validate_settings(settings: Settings, role: Role) -> list[str]:
    """Raise StartupError for blocking problems; return warnings for the rest."""
    errors: list[str] = []
    warnings: list[str] = []
    if settings.AI_ENABLED:
        missing = [
            name
            for name in ("GEMINI_API_KEY", "GEMINI_MODEL")
            if not (getattr(settings, name) or "").strip()
        ]
        if missing:
            errors.append(
                f"AI_ENABLED=true but {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} "
                "not set. Set them in .env, or set AI_ENABLED=false."
            )
    if role == "worker" and not (settings.GITHUB_TOKEN or "").strip():
        errors.append(
            "GITHUB_TOKEN is not set. The worker needs it to read workflow runs from GitHub; "
            "add it to .env."
        )
    if role == "api":
        admin_hash = (settings.ADMIN_PASSWORD_HASH or "").strip()
        if admin_hash and not is_argon2id_hash(admin_hash):
            errors.append(INVALID_ADMIN_HASH)
        if admin_hash and len((settings.SESSION_SECRET or "").strip()) < 32:
            errors.append(
                "SESSION_SECRET must be set (at least 32 characters) when ADMIN_PASSWORD_HASH "
                'is set. Generate one with: python -c "import secrets; '
                'print(secrets.token_urlsafe(48))"'
            )
        if not admin_hash:
            warnings.append(
                "ADMIN_PASSWORD_HASH is not set: admin actions are disabled (read-only server)."
            )
        if not settings.COOKIE_SECURE:
            warnings.append(
                "COOKIE_SECURE=false: the session cookie may travel over plain HTTP. "
                "Sign-in is only allowed on localhost in this mode."
            )
    if role == "api" and not (settings.WEBHOOK_SECRET or "").strip():
        warnings.append(
            "WEBHOOK_SECRET is not set: GitHub webhooks are disabled (deliveries are rejected). "
            "Runs still arrive through the periodic sync."
        )
    if errors:
        raise StartupError(" ".join(errors))
    return warnings


def wait_for_database(
    engine: Engine,
    timeout_seconds: float,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Retry with backoff (0.5 s, 1 s, 2 s, ... capped at 5 s) while PostgreSQL is unreachable.

    Returns the number of attempts. Gives up with the "Cannot reach PostgreSQL at host:port"
    line after timeout_seconds; other connection errors (e.g. a wrong password) fail at once.
    """
    deadline = clock() + timeout_seconds
    delay = 0.5
    attempts = 0
    while True:
        attempts += 1
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return attempts
        except OperationalError as exc:
            if not is_unreachable(exc):
                reason = str(exc.orig or exc).strip().splitlines()[-1]
                raise StartupError(
                    f"Cannot connect to PostgreSQL at {engine.url.host or 'localhost'}:"
                    f"{engine.url.port or 5432}: {reason}"
                ) from None
            remaining = deadline - clock()
            if remaining <= 0:
                raise StartupError(unreachable_message(engine.url)) from None
            logger.warning(
                "PostgreSQL is not reachable yet; retrying in %.1fs (%.0fs left)",
                min(delay, remaining),
                remaining,
            )
            sleep(min(delay, remaining))
            delay = min(delay * 2, 5.0)


def run_startup_checks(settings: Settings, engine: Engine, role: Role) -> None:
    """Settings, then the database, then the schema. Raises StartupError on the first problem."""
    for warning in validate_settings(settings, role):
        logger.warning(warning)
    wait_for_database(engine, settings.DB_STARTUP_WAIT_SECONDS)
    if settings.SCHEMA_CHECK_ENABLED:
        try:
            with engine.connect() as connection:
                check_schema(connection)
        except SchemaOutdated as exc:
            raise StartupError(str(exc)) from None
