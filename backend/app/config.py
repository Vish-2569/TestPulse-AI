import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_file() -> Path | None:
    """The .env to read: PROJECT_ROOT/.env unless TESTPULSE_ENV_FILE names another file, or
    "none" to read none (the test suite does this so a developer's .env never affects it)."""
    override = os.environ.get("TESTPULSE_ENV_FILE")
    if override is None:
        return PROJECT_ROOT / ".env"
    return None if override.strip().lower() == "none" else Path(override)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_file(), env_file_encoding="utf-8", extra="ignore"
    )

    DATABASE_URL: str = "postgresql+psycopg://localhost:5432/testpulse"
    # Refuse to start when the database is not at the code's Alembic head revision.
    SCHEMA_CHECK_ENABLED: bool = True
    # How long the API and worker wait for PostgreSQL at startup before giving up.
    DB_STARTUP_WAIT_SECONDS: float = 20
    DB_CONNECT_TIMEOUT_SECONDS: int = 5
    # Per-statement limit for API requests (the worker is exempt: it waits on locks).
    DB_STATEMENT_TIMEOUT_SECONDS: int = 30
    # A worker whose heartbeat is older than this is reported as stale.
    WORKER_STALE_SECONDS: int = 180
    WORKER_HEARTBEAT_SECONDS: int = 15
    # "text" for people, "json" for log collectors (one JSON object per line).
    LOG_FORMAT: Literal["text", "json"] = "text"
    # Admin sign-in (docs/security.md). Without a hash, admin actions are disabled (read-only).
    ADMIN_PASSWORD_HASH: str | None = None  # argon2id: python -m scripts.hash_password
    SESSION_SECRET: str | None = None  # required (>= 32 chars) when ADMIN_PASSWORD_HASH is set
    SESSION_MAX_AGE_HOURS: float = 8
    # false only for plain-HTTP development on localhost / 127.0.0.1 (enforced at sign-in).
    COOKIE_SECURE: bool = True
    # Comma-separated proxy IPs or CIDRs whose X-Forwarded-For / X-Forwarded-Proto are trusted.
    TRUSTED_PROXIES: str = ""
    # Comma-separated origins allowed to call the API cross-origin (none: same origin only).
    ALLOWED_ORIGINS: str = ""
    DOCS_ENABLED: bool = True
    MAX_BODY_BYTES: int = 1_000_000
    WEBHOOK_MAX_BODY_BYTES: int = 25_000_000  # GitHub's own webhook payload cap
    # Per client IP and per API instance (in memory).
    RATE_LIMIT_LOGIN_PER_15_MIN: int = 5
    RATE_LIMIT_ANALYSIS_PER_HOUR: int = 10
    RATE_LIMIT_API_PER_MINUTE: int = 300
    GITHUB_TOKEN: str | None = None
    GITHUB_API_URL: str = "https://api.github.com"
    WEBHOOK_SECRET: str | None = None
    RATE_LIMIT_FLOOR: int = 100
    RECONCILE_INTERVAL_SECONDS: int = 600
    ARTIFACT_NAME_PATTERN: str = "test-results*"
    ARTIFACT_MAX_BYTES: int = 20_000_000
    FLAKY_WINDOW_RUNS: int = 30
    FLAKY_MIN_RUNS: int = 5
    FLAKY_FLIP_THRESHOLD: float = 0.1
    FLAKY_MIN_FLIPS: int = 2
    FLAKY_MIN_FAILURES: int = 2
    FAILING_STREAK: int = 3
    # Best pairwise F1 on the labelled set (python -m scripts.evaluate_clustering).
    CLUSTER_EPS: float = 0.3
    CLUSTER_MIN_SAMPLES: int = 2
    # AI analysis is off unless explicitly enabled; GEMINI_MODEL has no built-in default.
    AI_ENABLED: bool = False
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str | None = None
    AI_TIMEOUT_SECONDS: float = 30.0
    AI_TEMPERATURE: float = 0.2
    AI_MAX_PROMPT_CHARS: int = 12_000
    AI_MAX_CALLS_PER_DAY: int = 50


@lru_cache
def get_settings() -> Settings:
    return Settings()
