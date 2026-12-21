"""With PostgreSQL down, the E2E lock and seed print one clear line instead of a traceback."""

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from scripts.e2e_lock import EXIT_UNREACHABLE, is_unreachable, unreachable_message

BACKEND = Path(__file__).resolve().parents[1]


def closed_port() -> int:
    """A local port with nothing listening on it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.parametrize("module", ["scripts.e2e_lock", "scripts.seed_e2e"])
def test_unreachable_postgres_prints_one_line(module):
    port = closed_port()
    env = {
        **os.environ,
        "E2E_DATABASE_URL": f"postgresql+psycopg://u:p@localhost:{port}/testpulse_e2e",
    }
    args = [sys.executable, "-m", module] + (["--check"] if module == "scripts.e2e_lock" else [])
    result = subprocess.run(
        args, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == EXIT_UNREACHABLE
    expected = (
        f"Cannot reach PostgreSQL at localhost:{port}. Is Docker running? "
        "Start it with: docker compose up -d"
    )
    assert result.stderr.strip().splitlines() == [expected]
    assert "Traceback" not in result.stderr


def test_message_uses_the_url_host_and_port():
    assert unreachable_message("postgresql+psycopg://u:p@localhost:5433/testpulse_e2e") == (
        "Cannot reach PostgreSQL at localhost:5433. Is Docker running? "
        "Start it with: docker compose up -d"
    )
    assert unreachable_message("postgresql+psycopg://u:p@db/testpulse_e2e").startswith(
        "Cannot reach PostgreSQL at db:5432."
    )


def test_other_connection_errors_are_not_reported_as_unreachable():
    refused = OperationalError("connect", {}, Exception("port 5433 failed: Connection refused"))
    wrong_password = OperationalError(
        "connect", {}, Exception('FATAL:  password authentication failed for user "u"')
    )
    assert is_unreachable(refused)
    assert not is_unreachable(wrong_password)
