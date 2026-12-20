import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import db as database
from app.config import get_settings
from app.db import get_db
from app.routers import failure_groups, flaky, jobs, repos, runs, tests, webhooks
from app.schema_check import check_schema, schema_status

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Refuse to serve against an un-migrated database: queries would fail on missing columns.
    if get_settings().SCHEMA_CHECK_ENABLED:
        with database.engine.connect() as connection:
            check_schema(connection)
    yield


app = FastAPI(title="TestPulse API", version="0.1.0", lifespan=lifespan)
app.include_router(repos.router)
app.include_router(runs.router)
app.include_router(jobs.router)
app.include_router(flaky.router)
app.include_router(failure_groups.router)
app.include_router(tests.router)
app.include_router(webhooks.router)


@app.get("/api/health")
def health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    """schema: "ok" at the code's head revision, "outdated" otherwise, "unknown" if the
    database cannot be reached (the API itself is still up)."""
    try:
        schema = "ok" if schema_status(db.connection()).ok else "outdated"
    except SQLAlchemyError:
        logger.warning("Health check could not read the schema revision", exc_info=True)
        schema = "unknown"
    return {"status": "ok", "version": app.version, "schema": schema}
