from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import IngestJob


def enqueue(db: Session, type: str, payload: dict, *, commit: bool = True) -> IngestJob:
    """Use commit=False when enqueueing as part of a larger transaction."""
    job = IngestJob(type=type, payload=payload)
    db.add(job)
    db.flush()
    if commit:
        db.commit()
    return job


def claim_next(db: Session) -> IngestJob | None:
    job = db.scalar(
        select(IngestJob)
        .where(IngestJob.status == "queued", IngestJob.run_after <= func.now())
        .order_by(IngestJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if job is not None:
        job.status = "running"
        job.attempts += 1
        job.locked_at = func.now()
    db.commit()
    return job


def mark_done(db: Session, job: IngestJob) -> None:
    job.status = "done"
    job.finished_at = func.now()
    job.locked_at = None
    job.last_error = None
    db.commit()


def mark_failed(db: Session, job: IngestJob, error: str, *, retry: bool = True) -> None:
    job.locked_at = None
    if retry and job.attempts < job.max_attempts:
        delay = min(10 * 2**job.attempts, 600)
        job.status = "queued"
        job.run_after = func.now() + timedelta(seconds=delay)
        job.last_error = error[:2000]
    else:
        job.status = "failed"
        job.finished_at = func.now()
        job.last_error = error
    db.commit()


def requeue_stale(db: Session, older_than_seconds: int = 900) -> int:
    cutoff = func.now() - timedelta(seconds=older_than_seconds)
    result = db.execute(
        update(IngestJob)
        .where(IngestJob.status == "running", IngestJob.locked_at < cutoff)
        .values(status="queued", locked_at=None, run_after=func.now())
        .execution_options(synchronize_session="fetch")
    )
    db.commit()
    return result.rowcount
