from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import FailureGroup, IngestJob, Repository


def enqueue(db: Session, type: str, payload: dict, *, commit: bool = True) -> IngestJob:
    """Use commit=False when enqueueing as part of a larger transaction."""
    job = IngestJob(type=type, payload=payload)
    db.add(job)
    db.flush()
    if commit:
        db.commit()
    return job


def enqueue_sync(db: Session, repo_id: int) -> tuple[IngestJob, bool]:
    """Return the active sync or create one in the caller's transaction."""
    # Lock only this repository until the caller commits the check and enqueue.
    db.scalars(select(Repository.id).where(Repository.id == repo_id).with_for_update()).one()
    return enqueue_unique(db, "sync_repo", "repo_id", repo_id)


def enqueue_unique(
    db: Session, job_type: str, key: str, value: int | str, *, options: dict | None = None
) -> tuple[IngestJob, bool]:
    """Reuse an active job. The caller holds the corresponding parent row lock."""
    payload = {key: value}
    query = (
        select(IngestJob)
        .where(
            IngestJob.type == job_type,
            IngestJob.payload.contains(payload),
            IngestJob.status.in_(("queued", "running")),
        )
        .order_by(IngestJob.id)
        .limit(1)
    )
    # Keep a pending job from being claimed while its options are being upgraded.
    if options is not None:
        query = query.with_for_update().execution_options(populate_existing=True)
    job = db.scalar(query)
    if job is not None:
        return job, False
    return enqueue(db, job_type, {**(options or {}), **payload}, commit=False), True


def enqueue_analysis(db: Session, group_id: int, *, force: bool = False) -> tuple[IngestJob, bool]:
    """Dedupe on group alone; a manual request can upgrade a pending automatic job."""
    db.scalars(select(FailureGroup.id).where(FailureGroup.id == group_id).with_for_update()).one()
    job, created = enqueue_unique(
        db, "analyze_group", "group_id", group_id, options={"force": force}
    )
    if not created and force and job.status == "queued" and not job.payload.get("force"):
        job.payload = {**job.payload, "force": True}
        db.flush()
    return job, created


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


def release_claim(db: Session, job_id: int, attempt: int) -> bool:
    """Put a job interrupted by a forced shutdown back in the queue, as if never claimed.

    Only if this worker still owns the claim (status running, same attempt).
    """
    result = db.execute(
        update(IngestJob)
        .where(
            IngestJob.id == job_id,
            IngestJob.status == "running",
            IngestJob.attempts == attempt,
        )
        .values(
            status="queued",
            attempts=IngestJob.attempts - 1,
            locked_at=None,
            run_after=func.now(),
            last_error="Interrupted by a worker shutdown; requeued",
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1
