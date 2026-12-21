"""Where end-to-end tests run: a separate database whose name must end with "_e2e".

E2E_DATABASE_URL wins; otherwise the dev DATABASE_URL (from .env) with "_e2e" appended to the
database name, on the same Postgres server. Nothing here touches the dev database.
"""

import os
import re
import secrets

from argon2 import PasswordHasher
from sqlalchemy.engine import make_url

E2E_SUFFIX = "_e2e"
# Stored AI rows use this model name; the E2E API is told it is the current model.
E2E_MODEL = "gemini-e2e"
# The E2E admin password: test-only, also in frontend/e2e/support/seed.ts.
E2E_ADMIN_PASSWORD = "e2e-admin-password-for-tests-only"  # noqa: S105
SAFE_NAME = re.compile(r"^[a-z0-9_]+$")


def e2e_database_url() -> str:
    url = os.environ.get("E2E_DATABASE_URL")
    if not url:
        from app.config import Settings  # A fresh instance: never the cached app settings.

        base = make_url(Settings().DATABASE_URL)
        name = base.database or "testpulse"
        url = base.set(database=name if name.endswith(E2E_SUFFIX) else name + E2E_SUFFIX)
        url = url.render_as_string(hide_password=False)
    require_e2e(url)
    return url


def require_e2e(url: str) -> str:
    name = make_url(url).database or ""
    if not name.endswith(E2E_SUFFIX) or not SAFE_NAME.match(name):
        raise SystemExit(
            f"Refusing to use database {name!r}: E2E databases must be named like 'testpulse_e2e'."
        )
    return name


def e2e_environment(url: str) -> dict[str, str]:
    """Settings for every E2E process: the E2E database, AI off, schema check off, and a
    test-only admin account (these values exist only here, never in the dev .env)."""
    return {
        "DATABASE_URL": url,
        "AI_ENABLED": "false",
        "GEMINI_MODEL": E2E_MODEL,
        "GEMINI_API_KEY": "",
        "GITHUB_TOKEN": "",
        "SCHEMA_CHECK_ENABLED": "false",
        # Hashed at startup, so no hash or secret is stored in the repository.
        "ADMIN_PASSWORD_HASH": PasswordHasher().hash(E2E_ADMIN_PASSWORD),
        "SESSION_SECRET": secrets.token_urlsafe(48),
        # The E2E site is plain HTTP on 127.0.0.1 (allowed only on localhost).
        "COOKIE_SECURE": "false",
        # One machine runs the whole suite (and signs in several times) within minutes.
        "RATE_LIMIT_LOGIN_PER_15_MIN": "100",
        "RATE_LIMIT_API_PER_MINUTE": "5000",
    }


def apply_e2e_environment() -> str:
    """Point this process at the E2E database. Call before anything imports app.db."""
    url = e2e_database_url()
    os.environ.update(e2e_environment(url))
    return url
