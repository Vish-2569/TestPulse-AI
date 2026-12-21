import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import db as database
from app.config import get_settings
from app.db import get_db
from app.logging_setup import configure_logging
from app.middleware import RequestContextMiddleware
from app.readiness import readiness
from app.routers import failure_groups, flaky, jobs, repos, runs, tests, webhooks
from app.schemas import HealthOut, ReadyOut
from app.startup import StartupError, run_startup_checks

logger = logging.getLogger(__name__)


def exit_process(code: int) -> None:
    """Leave without the ASGI server printing a traceback (tests replace this)."""
    logging.shutdown()
    os._exit(code)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.LOG_FORMAT)
    database.use_statement_timeout(settings.DB_STATEMENT_TIMEOUT_SECONDS)
    try:
        run_startup_checks(settings, database.engine, "api")
    except StartupError as exc:
        logger.error(str(exc))
        exit_process(1)
    yield


app = FastAPI(title="TestPulse API", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)
app.include_router(repos.router)
app.include_router(runs.router)
app.include_router(jobs.router)
app.include_router(flaky.router)
app.include_router(failure_groups.router)
app.include_router(tests.router)
app.include_router(webhooks.router)


@app.get("/api/health", response_model=HealthOut)
def health() -> dict:
    """Liveness: the process is up. Cheap and never touches the database."""
    return {"status": "ok", "version": app.version}


@app.get(
    "/api/ready",
    response_model=ReadyOut,
    responses={503: {"model": ReadyOut, "description": "Database unreachable or schema outdated"}},
)
def ready(db: Annotated[Session, Depends(get_db)]):
    """503 only if this instance cannot serve requests (database or schema); a worker problem
    is status "degraded" with 200. Worker and queue details are always in checks."""
    result = readiness(db, get_settings())
    return JSONResponse(
        ReadyOut(**result).model_dump(mode="json"), status_code=200 if result["ready"] else 503
    )
