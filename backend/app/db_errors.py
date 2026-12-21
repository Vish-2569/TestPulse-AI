"""Recognise "PostgreSQL is not reachable" and say so in one safe line (no password)."""

import re

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError

# Errors that mean nothing is listening there, as opposed to e.g. a wrong password.
_UNREACHABLE = re.compile(
    r"connection refused|timeout expired|timed out|could not translate host name"
    r"|name or service not known|no such host|no connection could be made"
    r"|server closed the connection unexpectedly|terminating connection",
    re.IGNORECASE,
)


def is_unreachable(exc: OperationalError) -> bool:
    return bool(_UNREACHABLE.search(str(exc.orig or exc)))


def unreachable_message(url: str | URL) -> str:
    """Host and port only: the URL's password never appears in the message."""
    parsed = make_url(url)
    return (
        f"Cannot reach PostgreSQL at {parsed.host or 'localhost'}:{parsed.port or 5432}. "
        "Is Docker running? Start it with: docker compose up -d"
    )
