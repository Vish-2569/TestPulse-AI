"""The startup schema check and the schema field of /api/health."""

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import db as database
from app import schema_check
from app.config import get_settings
from app.main import app
from app.schema_check import SchemaOutdated, check_schema, code_head, schema_status

OLD_REVISION = "c4e7a9d2b815"


@pytest.fixture
def check_enabled(monkeypatch, test_engine):
    """Turn the startup check on and point the app's engine at the migrated test database."""
    monkeypatch.setattr(get_settings(), "SCHEMA_CHECK_ENABLED", True)
    monkeypatch.setattr(database, "engine", test_engine)
    # The migration fixture's logging config disables loggers that already exist.
    monkeypatch.setattr(schema_check.logger, "disabled", False)


@pytest.fixture
def code_ahead(monkeypatch):
    """Simulate code with a newer migration than the database has."""
    monkeypatch.setattr(schema_check, "code_head", lambda: "f00dfeedbeef")


def test_code_head_is_the_latest_migration():
    assert code_head() == "d8f2b6a1c904"


def test_status_is_ok_on_a_migrated_database(test_engine):
    with test_engine.connect() as connection:
        status = schema_status(connection)
        assert (status.db, status.code, status.ok) == (code_head(), code_head(), True)
        assert check_schema(connection) == status


def test_status_reports_an_older_database(test_engine, caplog):
    schema_check.logger.disabled = False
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
    message = (
        f"Database schema is out of date (db: {OLD_REVISION}, code: {code_head()}). "
        "Run: alembic upgrade head"
    )
    assert str(error.value) == message
    assert ("app.schema_check", logging.ERROR, message) in caplog.record_tuples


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


def test_startup_succeeds_when_the_schema_is_current(check_enabled):
    with TestClient(app) as started:
        assert started.get("/openapi.json").status_code == 200


def test_startup_fails_when_the_schema_is_outdated(check_enabled, code_ahead, caplog):
    with pytest.raises(SchemaOutdated, match=r"Run: alembic upgrade head"), TestClient(app):
        pass
    assert any(
        record.levelno == logging.ERROR
        and record.getMessage()
        == f"Database schema is out of date (db: {code_head()}, code: f00dfeedbeef). "
        "Run: alembic upgrade head"
        for record in caplog.records
    )


def test_startup_skips_the_check_when_disabled(monkeypatch, code_ahead, test_engine):
    monkeypatch.setattr(database, "engine", test_engine)
    assert get_settings().SCHEMA_CHECK_ENABLED is False
    with TestClient(app) as started:
        assert started.get("/openapi.json").status_code == 200


def test_health_reports_ok(client):
    assert client.get("/api/health").json()["schema"] == "ok"


def test_health_reports_outdated(client, code_ahead):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0", "schema": "outdated"}
