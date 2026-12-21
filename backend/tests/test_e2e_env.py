"""The E2E environment never points at a database whose name lacks the "_e2e" suffix."""

import pytest
from argon2 import PasswordHasher

from scripts import e2e_env


def test_explicit_url_must_end_with_e2e(monkeypatch):
    monkeypatch.setenv("E2E_DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/testpulse")
    with pytest.raises(SystemExit, match="Refusing to use database 'testpulse'"):
        e2e_env.e2e_database_url()


def test_explicit_e2e_url_is_used(monkeypatch):
    url = "postgresql+psycopg://u:p@db:5432/testpulse_e2e"
    monkeypatch.setenv("E2E_DATABASE_URL", url)
    assert e2e_env.e2e_database_url() == url


def test_default_appends_the_suffix_to_the_dev_database(monkeypatch):
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:secret@localhost:5433/testpulse")
    assert (
        e2e_env.e2e_database_url() == "postgresql+psycopg://u:secret@localhost:5433/testpulse_e2e"
    )


@pytest.mark.parametrize(
    "name", ["testpulse", "testpulse_e2e_copy", "", 'x_e2e"; DROP', "Prod_e2e"]
)
def test_unsafe_names_are_refused(name):
    with pytest.raises(SystemExit):
        e2e_env.require_e2e(f"postgresql+psycopg://u:p@localhost/{name}")


def test_environment_disables_ai_and_the_schema_check():
    env = e2e_env.e2e_environment("postgresql+psycopg://u:p@localhost/testpulse_e2e")
    assert env["AI_ENABLED"] == "false" and env["SCHEMA_CHECK_ENABLED"] == "false"
    assert env["GEMINI_MODEL"] == e2e_env.E2E_MODEL and env["GITHUB_TOKEN"] == ""


def test_environment_has_a_test_only_admin_account():
    env = e2e_env.e2e_environment("postgresql+psycopg://u:p@localhost/testpulse_e2e")
    assert PasswordHasher().verify(env["ADMIN_PASSWORD_HASH"], e2e_env.E2E_ADMIN_PASSWORD)
    assert len(env["SESSION_SECRET"]) >= 32
    # A fresh secret per process: nothing to leak from the repository.
    other = e2e_env.e2e_environment("postgresql+psycopg://u:p@localhost/testpulse_e2e")
    assert other["SESSION_SECRET"] != env["SESSION_SECRET"]
    assert env["COOKIE_SECURE"] == "false"
