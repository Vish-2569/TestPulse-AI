import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing

from sqlalchemy import func, select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app import db as database
from app.ai.client import AIConfigError, AIUnavailable
from app.config import get_settings
from app.db import SessionLocal
from app.github_client import GitHubClient, RateLimitLow, get_github_client
from app.heartbeat import Heartbeat
from app.logging_setup import configure_logging as _configure_logging
from app.models import IngestJob, Repository, WorkflowRun
from app.queue import (
    claim_next,
    enqueue_sync,
    enqueue_unique,
    mark_done,
    mark_failed,
    release_claim,
    requeue_stale,
)
from app.services.ai_analysis import AIBudgetReached, AIClientFactory, analyze_group
from app.services.backfill import backfill_repo
from app.services.failure_grouping import process_run_failures
from app.services.flaky import score_repository
from app.services.group_clusters import recluster_repository
from app.services.junit_ingest import ingest_run_tests
from app.startup import StartupError, run_startup_checks

# A fixed name: run as `python -m app.worker`, __name__ would be "__main__".
logger = logging.getLogger("app.worker")
ClientFactory = Callable[[], GitHubClient]


def _deferred_until(exc: RateLimitLow | AIBudgetReached):
    """When a deferred job becomes due, always on the database clock that claim_next uses."""
    if isinstance(exc, AIBudgetReached):
        return exc.reset_at  # already the database's next UTC midnight
    return func.now() + exc.retry_after


def reconcile_due(last_run: float | None, now: float, interval: int) -> bool:
    return last_run is None or now - last_run >= interval


def enqueue_reconcile(db: Session) -> int:
    queued = 0
    for repo_id in db.scalars(select(Repository.id).order_by(Repository.id)):
        try:
            _, created = enqueue_sync(db, repo_id)
        except NoResultFound:
            # The repository was disconnected between listing and locking it.
            continue
        if created:
            queued += 1
    db.commit()
    return queued


def sync_repo(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    repo = db.get(Repository, payload["repo_id"])
    if repo is None:
        logger.info("Repository %s no longer exists; skipping sync", payload["repo_id"])
        return
    with closing(github_client_factory()) as github:
        backfill_repo(db, github, repo)
    unchecked = (
        select(WorkflowRun.id)
        .where(
            WorkflowRun.repo_id == payload["repo_id"],
            WorkflowRun.status == "completed",
            WorkflowRun.tests_checked_at.is_(None),
        )
        .order_by(WorkflowRun.id)
        .with_for_update()
    )
    for run_id in db.scalars(unchecked):
        enqueue_unique(db, "ingest_tests", "run_id", run_id)
    # Backfill grouping for failed runs whose tests were checked before grouping existed.
    ungrouped = (
        select(WorkflowRun.id)
        .where(
            WorkflowRun.repo_id == payload["repo_id"],
            WorkflowRun.conclusion == "failure",
            WorkflowRun.tests_checked_at.is_not(None),
            WorkflowRun.failures_processed_at.is_(None),
        )
        .order_by(WorkflowRun.id)
        .with_for_update()
    )
    for run_id in db.scalars(ungrouped):
        enqueue_unique(db, "group_failures", "run_id", run_id)
    db.commit()


def ingest_tests(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    run_id = payload["run_id"]
    run = db.get(WorkflowRun, run_id)
    if run is None or run.tests_checked_at is not None or run.status != "completed":
        logger.info("Run %s is missing, incomplete or already checked; skipping ingestion", run_id)
        return
    repo = db.get(Repository, run.repo_id)
    if repo is None:
        logger.info("Repository for run %s no longer exists; skipping ingestion", run_id)
        return
    with closing(github_client_factory()) as github:
        summary = ingest_run_tests(db, github, repo, run)
    logger.info(
        "run_id=%s artifacts_found=%s artifacts_ingested=%s tests_ingested=%s",
        run_id,
        summary["artifacts_found"],
        summary["artifacts_ingested"],
        summary["tests_ingested"],
    )

    if run.conclusion == "failure":
        # Lock the run so concurrent ingests queue at most one grouping job for it.
        locked = db.scalar(select(WorkflowRun.id).where(WorkflowRun.id == run.id).with_for_update())
        if locked is not None:
            enqueue_unique(db, "group_failures", "run_id", run.id)
        db.commit()

    if run.head_branch == repo.default_branch:
        # Lock the repository so concurrent ingests queue at most one scoring job.
        locked = db.scalar(select(Repository.id).where(Repository.id == repo.id).with_for_update())
        if locked is not None:
            enqueue_unique(db, "score_flaky", "repo_id", repo.id)
        db.commit()


def score_flaky(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    repo = db.get(Repository, payload["repo_id"])
    if repo is None:
        logger.info("Repository %s no longer exists; skipping scoring", payload["repo_id"])
        return
    summary = score_repository(db, repo)
    logger.info(
        "repo_id=%s tests_scored=%s flaky=%s failing=%s stable=%s insufficient_data=%s",
        payload["repo_id"],
        summary["tests_scored"],
        summary["flaky"],
        summary["failing"],
        summary["stable"],
        summary["insufficient_data"],
    )


def group_failures(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    run_id = payload["run_id"]
    run = db.get(WorkflowRun, run_id)
    if run is None or run.failures_processed_at is not None:
        logger.info("Run %s is missing or already grouped; skipping", run_id)
        return
    repo = db.get(Repository, run.repo_id)
    if repo is None:
        logger.info("Repository for run %s no longer exists; skipping grouping", run_id)
        return
    with closing(github_client_factory()) as github:
        summary = process_run_failures(db, github, repo, run)
    logger.info(
        "run_id=%s test_failures=%s job_failures=%s groups_created=%s groups_updated=%s "
        "logs_downloaded=%s",
        run_id,
        summary["test_failures"],
        summary["job_failures"],
        summary["groups_created"],
        summary["groups_updated"],
        summary["logs_downloaded"],
    )
    if summary["groups_created"]:
        # Lock the repository so concurrent grouping jobs queue at most one clustering job.
        locked = db.scalar(select(Repository.id).where(Repository.id == repo.id).with_for_update())
        if locked is not None:
            enqueue_unique(db, "cluster_groups", "repo_id", repo.id)
        db.commit()


def cluster_groups(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    repo = db.get(Repository, payload["repo_id"])
    if repo is None:
        logger.info("Repository %s no longer exists; skipping clustering", payload["repo_id"])
        return
    summary = recluster_repository(db, repo)
    logger.info(
        "repo_id=%s groups=%s clusters=%s clustered_groups=%s",
        payload["repo_id"],
        summary["groups"],
        summary["clusters"],
        summary["clustered_groups"],
    )


HANDLERS = {
    "sync_repo": sync_repo,
    "ingest_tests": ingest_tests,
    "score_flaky": score_flaky,
    "group_failures": group_failures,
    "cluster_groups": cluster_groups,
    "analyze_group": analyze_group,
}


def run_once(
    session_factory: Callable[[], Session],
    github_client_factory: ClientFactory,
    ai_client_factory: AIClientFactory | None = None,
) -> bool:
    with session_factory() as db:
        job = claim_next(db)
        if job is None:
            return False

        started = time.monotonic()
        job_id, job_type, attempt = job.id, job.type, job.attempts
        handler = HANDLERS.get(job_type)
        retry = handler is not None
        error = None
        rate_limit = None
        if handler is None:
            error = f"Unknown job type: {job_type}"
        else:
            try:
                factory = (
                    ai_client_factory if job_type == "analyze_group" else github_client_factory
                )
                handler(db, job.payload, factory)
            except (RateLimitLow, AIBudgetReached) as exc:
                db.rollback()
                rate_limit = exc
            except (AIConfigError, AIUnavailable) as exc:
                db.rollback()
                retry = not isinstance(exc, AIConfigError)
                error = (
                    "AI service unavailable"
                    if retry
                    else "AI configuration invalid; check key and model"
                )
                logger.warning("Job %s (%s): %s", job_id, job_type, error)
            except (KeyboardInterrupt, SystemExit):
                # A forced shutdown (second Ctrl+C) interrupted the job: requeue it untouched.
                db.rollback()
                if release_claim(db, job_id, attempt):
                    logger.warning(
                        "Job %s (%s) interrupted; put back in the queue", job_id, job_type
                    )
                raise
            except Exception as exc:
                db.rollback()
                if job_type == "analyze_group":
                    # SDK exception messages and tracebacks can contain request data.
                    error = f"AI analysis failed: {type(exc).__name__}"
                    logger.error("Job %s: %s", job_id, error)
                else:
                    error = str(exc)
                    logger.exception("Job %s (%s) raised an exception", job_id, job_type)

        # A stale claim may have been requeued and picked up by another worker.
        current = db.get(IngestJob, job_id, with_for_update=True, populate_existing=True)
        if current is None or current.status != "running" or current.attempts != attempt:
            result = "claim expired"
        elif rate_limit is not None:
            current.status = "queued"
            current.attempts = attempt - 1
            current.run_after = _deferred_until(rate_limit)
            current.locked_at = None
            current.last_error = str(rate_limit)
            db.commit()
            logger.warning("Job %s (%s) %s", job_id, job_type, rate_limit)
            result = "deferred"
        elif error is None:
            mark_done(db, current)
            result = "done"
        else:
            mark_failed(db, current, error, retry=retry)
            result = current.status

        logger.info(
            "job_id=%s type=%s result=%s duration=%.3fs",
            job_id,
            job_type,
            result,
            time.monotonic() - started,
        )
        return True


def configure_logging() -> None:
    _configure_logging(get_settings().LOG_FORMAT)


def run_worker(
    stop: threading.Event,
    session_factory: Callable[[], Session],
    github_client_factory: ClientFactory,
    ai_client_factory: AIClientFactory | None = None,
    *,
    heartbeat_seconds: float | None = None,
    idle_wait: float = 2.0,
) -> None:
    """Process jobs until stop is set. The current job always finishes (or, if a forced
    shutdown interrupts it, goes back to the queue); then the worker is marked stopped."""
    settings = get_settings()
    heartbeat = Heartbeat(session_factory, heartbeat_seconds or settings.WORKER_HEARTBEAT_SECONDS)
    heartbeat.start()
    next_recovery = 0.0
    last_reconcile = None
    interval = settings.RECONCILE_INTERVAL_SECONDS
    try:
        while not stop.is_set():
            if time.monotonic() >= next_recovery:
                with session_factory() as db:
                    recovered = requeue_stale(db)
                if recovered:
                    logger.info("Requeued %s stale jobs", recovered)
                next_recovery = time.monotonic() + 60
            if reconcile_due(last_reconcile, time.monotonic(), interval):
                with session_factory() as db:
                    queued = enqueue_reconcile(db)
                logger.info("Reconciliation queued %s repositories", queued)
                last_reconcile = time.monotonic()
            if not run_once(session_factory, github_client_factory, ai_client_factory):
                stop.wait(idle_wait)
    except KeyboardInterrupt:
        logger.warning("Forced shutdown")
    finally:
        heartbeat.stop()


def install_signal_handlers(stop: threading.Event) -> None:
    """First Ctrl+C or SIGTERM: finish the current job, then exit. Second: stop now."""

    def handle(signum, frame) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        logger.info("Shutting down after the current job (press Ctrl+C again to stop now)")
        stop.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), handle)


def main() -> None:
    configure_logging()
    settings = get_settings()
    try:
        run_startup_checks(settings, database.engine, "worker")
    except StartupError as exc:
        logger.error(str(exc))
        sys.exit(1)
    stop = threading.Event()
    install_signal_handlers(stop)
    run_worker(stop, SessionLocal, get_github_client)
    logger.info("Worker stopped cleanly")


if __name__ == "__main__":
    main()
