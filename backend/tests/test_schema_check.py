"""The startup schema check in the API and the worker: matching, outdated, disabled."""

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import db as database
from app import main as api_main
from app import schema_check, worker
from app.config import get_settings
from app.main import app
from app.schema_check import SchemaOutdated, check_schema, code_head, schema_status

OLD_REVISION = "d8f2b6a1c904"
OUTDATED = (
    "Database schema is out of date (db: {db}, code: f00dfeedbeef). Run: alembic upgrade head"
)


class Exited(Exception):
    """Stands in for os._exit / sys.exit so a failed startup can be asserted."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@pytest.fixture
def startup_env(monkeypatch, test_engine):
    """Checks on, the app engine pointed at the migrated test database, exits observable."""
    settings = get_settings()
    monkeypatch.setattr(settings, "SCHEMA_CHECK_ENABLED", True)
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "ghp_" + "x" * 36)
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(database, "engine", test_engine)

    def fail(code):
        raise Exited(code)

    monkeypatch.setattr(api_main, "exit_process", fail)
    monkeypatch.setattr(worker.sys, "exit", fail)
    ran = []
    monkeypatch.setattr(worker, "run_worker", lambda *args, **kwargs: ran.append(True))
    monkeypatch.setattr(worker, "install_signal_handlers", lambda stop: None)
    return ran


@pytest.fixture
def code_ahead(monkeypatch):
    """Simulate code with a newer migration than the database has."""
    monkeypatch.setattr(schema_check, "code_head", lambda: "f00dfeedbeef")


def test_code_head_is_the_latest_migration():
    assert code_head() == "e3a9c1f7b240"


def test_status_is_ok_on_a_migrated_database(test_engine):
    with test_engine.connect() as connection:
        status = schema_status(connection)
        assert (status.db, status.code, status.ok) == (code_head(), code_head(), True)
        assert check_schema(connection) == status


def test_status_reports_an_older_database(test_engine):
    with test_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(
                text("UPDATE alembic_version SET version_num = :old"), {"old": OLD_REVISION}
            )
            status = schema_status(connection)
            assert (status.db, status.ok) == (OLD_REVISION, False)
            with pytest.raises(SchemaOutdated) as error:
                check_schema(connection)
        finally:
            transaction.rollback()
    assert str(error.value) == (
        f"Database schema is out of date (db: {OLD_REVISION}, code: {code_head()}). "
        "Run: alembic upgrade head"
    )


def test_a_database_never_migrated_reports_none(test_engine):
    with test_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("DROP TABLE alembic_version"))
            status = schema_status(connection)
        finally:
            transaction.rollback()
    assert status.db is None and not status.ok
    assert status.message.startswith("Database schema is out of date (db: none, code: ")


# ------------------------------------------------------------------------------- API


def test_api_starts_when_the_schema_matches(startup_env):
    with TestClient(app) as started:
        assert started.get("/api/health").status_code == 200


def test_api_exits_non_zero_when_the_schema_is_outdated(startup_env, code_ahead, caplog):
    with pytest.raises(Exited) as exited, TestClient(app):
        pass
    assert exited.value.code == 1
    assert ("app.main", logging.ERROR, OUTDATED.format(db=code_head())) in caplog.record_tuples
    assert "Traceback" not in caplog.text


def test_api_skips_the_check_when_disabled(startup_env, code_ahead, monkeypatch):
    monkeypatch.setattr(get_settings(), "SCHEMA_CHECK_ENABLED", False)
    with TestClient(app) as started:
        assert started.get("/api/health").status_code == 200


# ---------------------------------------------------------------------------- worker


def test_worker_starts_when_the_schema_matches(startup_env):
    worker.main()
    assert startup_env == [True]


def test_worker_exits_non_zero_when_the_schema_is_outdated(startup_env, code_ahead, caplog):
    with pytest.raises(Exited) as exited:
        worker.main()
    assert exited.value.code == 1
    assert startup_env == []
    assert ("app.worker", logging.ERROR, OUTDATED.format(db=code_head())) in caplog.record_tuples


def test_worker_skips_the_check_when_disabled(startup_env, code_ahead, monkeypatch):
    monkeypatch.setattr(get_settings(), "SCHEMA_CHECK_ENABLED", False)
    worker.main()
    assert startup_env == [True]
