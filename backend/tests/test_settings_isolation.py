"""The test suite's settings come only from tests/__init__.py, never from a local .env.

A temporary .env with conflicting values is offered to a fresh interpreter in two ways: through
TESTPULSE_ENV_FILE and as shell environment variables. Importing the test package must leave
every setting at its explicit test value. A control run without the test package shows that the
temporary .env really is read, so the check cannot pass by accident.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from app.config import Settings, get_settings
from tests import TEST_SETTINGS

BACKEND = Path(__file__).resolve().parents[1]
# Conflicting, obviously fake values (no real secret is read or printed).
CONFLICTING = {
    "COOKIE_SECURE": "false",
    "AI_ENABLED": "true",
    "GEMINI_MODEL": "model-from-local-env",
    "GEMINI_API_KEY": "fake-key-from-local-env",
    "ADMIN_PASSWORD_HASH": "$argon2id$v=19$m=8,t=1,p=1$ZmFrZQ$ZmFrZS1oYXNo",
    "SESSION_SECRET": "fake-secret-from-local-env-" + "y" * 16,
    "DATABASE_URL": "postgresql+psycopg://someone:fake@db.example:5432/dev",
    "SCHEMA_CHECK_ENABLED": "true",
    "RATE_LIMIT_LOGIN_PER_15_MIN": "999",
    "GITHUB_TOKEN": "fake-token-from-local-env",
}
# Prints only names and whether each value equals the expected test value, never the values.
PROBE = """
import json, sys
{prelude}
from app.config import get_settings
settings = get_settings()
expected = json.loads(sys.argv[1])
print(json.dumps({{name: _matches(getattr(settings, name), value) for name, value in expected.items()}}))
"""
MATCHES = """
def _matches(actual, expected):
    if expected is None:
        return actual is None
    if isinstance(actual, bool):
        return actual == (expected.lower() == "true")
    if isinstance(actual, (int, float)):
        return float(actual) == float(expected)
    return str(actual) == expected
"""


def probe(tmp_path: Path, *, import_tests: bool, expected: dict) -> dict[str, bool]:
    env_file = tmp_path / ".env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in CONFLICTING.items()), encoding="utf-8")
    environment = {key: value for key, value in os.environ.items() if key not in TEST_SETTINGS}
    environment["TESTPULSE_ENV_FILE"] = str(env_file)
    if import_tests:
        environment.update(CONFLICTING)  # shell variables must not win either
    prelude = MATCHES + ("import tests" if import_tests else "")
    result = subprocess.run(
        [sys.executable, "-c", PROBE.format(prelude=prelude), json.dumps(expected)],
        cwd=BACKEND,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_a_local_env_file_never_changes_test_settings(tmp_path):
    checked = {name: TEST_SETTINGS[name] for name in CONFLICTING if name != "ADMIN_PASSWORD_HASH"}
    assert probe(tmp_path, import_tests=True, expected=checked) == dict.fromkeys(checked, True)


def test_the_temporary_env_file_is_really_read_without_the_test_package(tmp_path):
    # Control: proves the check above is not vacuous.
    read = probe(tmp_path, import_tests=False, expected=CONFLICTING)
    assert read == dict.fromkeys(CONFLICTING, True)


def test_every_setting_has_an_explicit_test_value():
    assert set(TEST_SETTINGS) == set(Settings.model_fields)
    assert os.environ["TESTPULSE_ENV_FILE"] == "none"
    assert Settings.model_config["env_file"] is None


def test_the_running_suite_uses_the_test_values():
    settings = get_settings()
    assert settings.COOKIE_SECURE is True
    assert settings.AI_ENABLED is False
    assert settings.GEMINI_MODEL is None and settings.GEMINI_API_KEY is None
    assert settings.GITHUB_TOKEN is None and settings.WEBHOOK_SECRET is None
    assert settings.DATABASE_URL == TEST_SETTINGS["DATABASE_URL"]
    assert settings.SESSION_SECRET == TEST_SETTINGS["SESSION_SECRET"]
    assert settings.ADMIN_PASSWORD_HASH == TEST_SETTINGS["ADMIN_PASSWORD_HASH"]
