"""Read the database clock in tests, so scheduling assertions never compare two clocks."""

from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

_NEXT_UTC_MIDNIGHT = text(
    "SELECT date_trunc('day', clock_timestamp() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
    " + interval '1 day'"
)


def db_time(db: Session) -> datetime:
    """The database's current time (clock_timestamp, not the transaction start of now())."""
    return db.scalar(select(func.clock_timestamp()))


def db_next_utc_midnight(db: Session) -> datetime:
    return db.scalar(_NEXT_UTC_MIDNIGHT)
