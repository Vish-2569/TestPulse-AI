"""Readiness: can this API serve real requests right now? (Liveness is /api/health.)"""

from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.heartbeat import worker_status
from app.models import IngestJob
from app.schema_check import schema_status

# Readiness must answer quickly even when the database is struggling.
CHECK_TIMEOUT = "2s"


def queue_stats(db: Session) -> dict:
    row = db.execute(
        select(
            func.count().filter(IngestJob.status == "queued").label("queued"),
            func.count().filter(IngestJob.status == "running").label("running"),
            func.count().filter(IngestJob.status == "failed").label("failed"),
            func.extract(
                "epoch",
                func.now() - func.min(IngestJob.created_at).filter(IngestJob.status == "queued"),
            ).label("oldest_queued_age"),
        )
    ).one()
    return {
        "queued": row.queued,
        "running": row.running,
        "failed": row.failed,
        "oldest_queued_age_seconds": None
        if row.oldest_queued_age is None
        else round(float(row.oldest_queued_age), 1),
    }


def readiness(db: Session, settings: Settings) -> dict:
    """Ready when this API instance can serve requests: the database answers and the schema is
    current. Only that decides 503 vs 200.

    The worker and the queue are reported but never make the API "not ready": a load balancer
    would otherwise pull a healthy API out of rotation because a separate process is down. A
    stale, stopped or never-seen worker gives status "degraded" (200) instead.
    """
    checks: dict = {
        "database": "unreachable",
        "schema": "unknown",
        "worker": {"status": "unknown", "last_seen_at": None},
        "queue": None,
    }
    try:
        db.execute(text(f"SET LOCAL statement_timeout = '{CHECK_TIMEOUT}'"))
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
        checks["schema"] = "ok" if schema_status(db.connection()).ok else "outdated"
        if checks["schema"] == "ok":
            checks["worker"] = worker_status(db, settings.WORKER_STALE_SECONDS)
            checks["queue"] = queue_stats(db)
    except SQLAlchemyError:
        db.rollback()
    worker = checks["worker"]
    if isinstance(worker.get("last_seen_at"), datetime):
        worker["last_seen_at"] = worker["last_seen_at"].isoformat()
    ready = checks["database"] == "ok" and checks["schema"] == "ok"
    status = "not_ready" if not ready else ("ok" if worker["status"] == "ok" else "degraded")
    return {"ready": ready, "status": status, "checks": checks}
