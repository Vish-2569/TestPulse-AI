"""One E2E run at a time: a PostgreSQL advisory lock on the E2E database.

Every run re-seeds the same database, so two runs at once would reset data under each other.
The lock is session-level: it lives as long as the holding connection, so it is released when
the run ends, when it fails, and even when the holding process is killed.

    python -m scripts.e2e_lock --check   # exit 3 with "Another E2E run is in progress" if held
                                         # exit 4 with one line if PostgreSQL is unreachable
"""

import argparse
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.pool import NullPool

from scripts.e2e_env import e2e_database_url, require_e2e

# An arbitrary constant; advisory lock keys are per database.
E2E_LOCK_KEY = 7_357_002_202
IN_PROGRESS = "Another E2E run is in progress"
EXIT_IN_PROGRESS = 3
EXIT_UNREACHABLE = 4
# Connection errors that mean "nothing is listening there", as opposed to e.g. a wrong password.
_UNREACHABLE = re.compile(
    r"connection refused|timeout expired|timed out|could not translate host name"
    r"|name or service not known|no such host|no connection could be made",
    re.IGNORECASE,
)


def is_unreachable(exc: OperationalError) -> bool:
    return bool(_UNREACHABLE.search(str(exc.orig or exc)))


def unreachable_message(url: str) -> str:
    parsed = make_url(url)
    return (
        f"Cannot reach PostgreSQL at {parsed.host or 'localhost'}:{parsed.port or 5432}. "
        "Is Docker running? Start it with: docker compose up -d"
    )


class E2ERunInProgress(RuntimeError):
    def __init__(self) -> None:
        super().__init__(IN_PROGRESS)


@contextmanager
def advisory_lock(engine: Engine, key: int = E2E_LOCK_KEY) -> Iterator[Connection]:
    """Hold the lock for the duration of the block; raise E2ERunInProgress if it is taken."""
    connection = engine.connect()
    try:
        acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
        # End the implicit transaction; the session-level lock stays with the connection.
        connection.commit()
        if not acquired:
            raise E2ERunInProgress()
        try:
            yield connection
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()
    finally:
        connection.close()


def ensure_database(url: str) -> None:
    """Create the E2E database if it does not exist yet (the lock lives inside it)."""
    name = require_e2e(url)
    admin = create_engine(
        make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    try:
        with admin.connect() as connection:
            exists = connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            )
            if not exists:
                try:
                    connection.execute(text(f'CREATE DATABASE "{name}"'))
                except ProgrammingError:
                    pass  # Created by a concurrent run between the check and the CREATE.
    finally:
        admin.dispose()


@contextmanager
def e2e_lock(url: str) -> Iterator[Connection]:
    """The run lock on the E2E database named by url (which must end with "_e2e")."""
    require_e2e(url)
    ensure_database(url)
    engine = create_engine(url, poolclass=NullPool)
    try:
        with advisory_lock(engine) as connection:
            yield connection
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if a run holds the lock")
    parser.parse_args()
    url = e2e_database_url()
    try:
        with e2e_lock(url):
            pass
    except E2ERunInProgress as exc:
        print(exc, file=sys.stderr)
        sys.exit(EXIT_IN_PROGRESS)
    except OperationalError as exc:
        if not is_unreachable(exc):
            raise
        print(unreachable_message(url), file=sys.stderr)
        sys.exit(EXIT_UNREACHABLE)


if __name__ == "__main__":
    main()
