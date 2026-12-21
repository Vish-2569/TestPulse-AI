"""The E2E server quiets per-request access lines; normal startup leaves them on."""

import logging

import pytest

from app.logging_setup import configure_logging
from scripts import e2e_server


@pytest.fixture
def access_logger():
    logger = logging.getLogger("app.access")
    level = logger.level
    yield logger
    logger.setLevel(level)


def test_e2e_server_sets_access_logs_to_warning(access_logger, monkeypatch):
    started = {}
    monkeypatch.setattr("sys.argv", ["e2e_server", "--port", "8999"])
    monkeypatch.setattr(e2e_server, "apply_e2e_environment", lambda: "postgresql://x/y_e2e")
    monkeypatch.setattr("scripts.e2e_lock.ensure_database", lambda url: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: started.update(kwargs, app=app))
    e2e_server.main()
    assert started["port"] == 8999
    assert access_logger.level == logging.WARNING
    # The app's own logging setup (run at startup) does not undo it.
    configure_logging("text")
    assert not access_logger.isEnabledFor(logging.INFO)
    assert access_logger.isEnabledFor(logging.WARNING)


def test_normal_logging_keeps_access_lines(access_logger):
    access_logger.setLevel(logging.NOTSET)
    configure_logging("text")
    assert access_logger.isEnabledFor(logging.INFO)
