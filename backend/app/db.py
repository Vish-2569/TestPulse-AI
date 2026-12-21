from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

# Set by the API at startup; the worker leaves it unset because its jobs wait on row and
# advisory locks (e.g. the AI budget lock held during a Gemini call).
_statement_timeout_ms: int | None = None


def build_engine(url: str) -> Engine:
    """pool_pre_ping replaces connections that died (e.g. Postgres restarted) before use, so
    the processes recover on their own; connect_timeout bounds a hanging connect."""
    engine = create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": get_settings().DB_CONNECT_TIMEOUT_SECONDS},
    )

    @event.listens_for(engine, "do_connect")
    def _apply_statement_timeout(dialect, conn_rec, cargs, cparams):
        if _statement_timeout_ms:
            # A connection parameter: no extra statement per connection or request.
            cparams["options"] = f"-c statement_timeout={_statement_timeout_ms}"

    return engine


def use_statement_timeout(seconds: int | None) -> None:
    """Applies to connections opened from now on (call before the pool fills)."""
    global _statement_timeout_ms
    _statement_timeout_ms = int(seconds * 1000) if seconds else None


engine = build_engine(get_settings().DATABASE_URL)
SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
