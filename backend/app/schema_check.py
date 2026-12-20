"""Compare the database's Alembic revision with the migrations shipped in the code."""

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection

logger = logging.getLogger(__name__)

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


class SchemaOutdated(RuntimeError):
    """The database is not at the code's head revision."""


@dataclass(frozen=True)
class SchemaStatus:
    db: str | None
    code: str

    @property
    def ok(self) -> bool:
        return self.db == self.code

    @property
    def message(self) -> str:
        return (
            f"Database schema is out of date (db: {self.db or 'none'}, code: {self.code}). "
            "Run: alembic upgrade head"
        )


@lru_cache
def code_head() -> str:
    """The head revision of the migration scripts (read once; scripts don't change at runtime)."""
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()


def schema_status(connection: Connection) -> SchemaStatus:
    """None for db means the database has no alembic_version table (never migrated)."""
    db = MigrationContext.configure(connection).get_current_revision()
    return SchemaStatus(db=db, code=code_head())


def check_schema(connection: Connection) -> SchemaStatus:
    """Log a clear error and raise SchemaOutdated unless the database is at head."""
    status = schema_status(connection)
    if not status.ok:
        logger.error(status.message)
        raise SchemaOutdated(status.message)
    return status
