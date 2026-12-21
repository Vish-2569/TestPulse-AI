"""Test settings. Imported by pytest before conftest.py and before any app module.

The test suite never reads a developer's .env (TESTPULSE_ENV_FILE=none), and every setting has
an explicit test value here, which also overrides anything inherited from the shell. A value of
None means "unset" (the setting's default). tests/test_settings_isolation.py checks this.
"""

import os

from argon2 import PasswordHasher

# Test-only admin credentials (a cheap argon2id hash of a password used nowhere else).
TEST_ADMIN_PASSWORD = "test-admin-password"
TEST_SESSION_SECRET = "s" * 48

TEST_SETTINGS: dict[str, str | None] = {
    # The tests' database is a testcontainers Postgres (conftest.test_engine). This URL is never
    # connected to: it only stops the app's import-time engine from pointing at a dev database.
    "DATABASE_URL": "postgresql+psycopg://testpulse:unused@127.0.0.1:9/testpulse_tests_unused",
    "SCHEMA_CHECK_ENABLED": "false",  # tests migrate their own database
    "DB_STARTUP_WAIT_SECONDS": "20",
    "DB_CONNECT_TIMEOUT_SECONDS": "5",
    "DB_STATEMENT_TIMEOUT_SECONDS": "30",
    "WORKER_STALE_SECONDS": "180",
    "WORKER_HEARTBEAT_SECONDS": "15",
    "LOG_FORMAT": "text",
    "ADMIN_PASSWORD_HASH": PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(
        TEST_ADMIN_PASSWORD
    ),
    "SESSION_SECRET": TEST_SESSION_SECRET,
    "SESSION_MAX_AGE_HOURS": "8",
    "COOKIE_SECURE": "true",
    "TRUSTED_PROXIES": "",
    "ALLOWED_ORIGINS": "",
    "DOCS_ENABLED": "true",
    "MAX_BODY_BYTES": "1000000",
    "WEBHOOK_MAX_BODY_BYTES": "25000000",
    "RATE_LIMIT_LOGIN_PER_15_MIN": "5",
    "RATE_LIMIT_ANALYSIS_PER_HOUR": "10",
    "RATE_LIMIT_API_PER_MINUTE": "300",
    "GITHUB_TOKEN": None,  # tests use a fake GitHub client
    "GITHUB_API_URL": "https://api.github.com",
    "WEBHOOK_SECRET": None,  # webhook tests set their own
    "RATE_LIMIT_FLOOR": "100",
    "RECONCILE_INTERVAL_SECONDS": "600",
    "ARTIFACT_NAME_PATTERN": "test-results*",
    "ARTIFACT_MAX_BYTES": "20000000",
    "FLAKY_WINDOW_RUNS": "30",
    "FLAKY_MIN_RUNS": "5",
    "FLAKY_FLIP_THRESHOLD": "0.1",
    "FLAKY_MIN_FLIPS": "2",
    "FLAKY_MIN_FAILURES": "2",
    "FAILING_STREAK": "3",
    "CLUSTER_EPS": "0.3",
    "CLUSTER_MIN_SAMPLES": "2",
    "AI_ENABLED": "false",  # tests never call Gemini; AI tests enable it with a fake client
    "GEMINI_API_KEY": None,
    "GEMINI_MODEL": None,
    "AI_TIMEOUT_SECONDS": "30",
    "AI_TEMPERATURE": "0.2",
    "AI_MAX_PROMPT_CHARS": "12000",
    "AI_MAX_CALLS_PER_DAY": "50",
}


def apply_test_settings() -> None:
    os.environ["TESTPULSE_ENV_FILE"] = "none"
    for name, value in TEST_SETTINGS.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


apply_test_settings()
