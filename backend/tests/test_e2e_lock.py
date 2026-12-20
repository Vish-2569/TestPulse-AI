"""The E2E run lock: one holder at a time, released on exit and on failure."""

import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from scripts.e2e_lock import E2E_LOCK_KEY, IN_PROGRESS, E2ERunInProgress, advisory_lock

BACKEND = Path(__file__).resolve().parents[1]
HOLDER_SCRIPT = """
import sys
from sqlalchemy import create_engine
from scripts.e2e_lock import advisory_lock
with advisory_lock(create_engine(sys.argv[1])):
    print("locked", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def lock_engine(test_engine):
    engine = create_engine(test_engine.url, poolclass=NullPool)
    yield engine
    engine.dispose()


def held_by_anyone(engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.scalar(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND objid = (:key)::bigint % 4294967296 AND granted"
                ),
                {"key": E2E_LOCK_KEY},
            )
        )


def test_a_second_holder_is_refused_with_a_clear_message(lock_engine):
    with advisory_lock(lock_engine):
        assert held_by_anyone(lock_engine)
        with pytest.raises(E2ERunInProgress, match=f"^{IN_PROGRESS}$"), advisory_lock(lock_engine):
            pass
    assert not held_by_anyone(lock_engine)
    # Free again: the next run gets it.
    with advisory_lock(lock_engine):
        pass


def test_the_lock_is_released_when_the_run_fails(lock_engine):
    with pytest.raises(ValueError), advisory_lock(lock_engine):
        raise ValueError("seed failed")
    assert not held_by_anyone(lock_engine)
    with advisory_lock(lock_engine):
        pass


def test_the_lock_is_released_when_the_holding_process_dies(lock_engine):
    # A separate process holds the lock, as Playwright's seed --hold does, then is killed.
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            HOLDER_SCRIPT,
            lock_engine.url.render_as_string(hide_password=False),
        ],
        cwd=BACKEND,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(E2ERunInProgress), advisory_lock(lock_engine):
            pass
    finally:
        holder.kill()
        holder.wait(timeout=30)
    # The server drops the dead session (and its lock) once it sees the connection close.
    deadline = time.monotonic() + 15
    while held_by_anyone(lock_engine):
        assert time.monotonic() < deadline, "lock still held 15 s after the holder died"
        time.sleep(0.1)
    with advisory_lock(lock_engine):
        pass
