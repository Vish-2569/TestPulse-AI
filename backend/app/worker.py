import logging
import time
from collections.abc import Callable
from contextlib import closing

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.github_client import GitHubClient, get_github_client
from app.models import IngestJob, Repository
from app.queue import claim_next, mark_done, mark_failed, requeue_stale
from app.services.backfill import backfill_repo

logger = logging.getLogger(__name__)
ClientFactory = Callable[[], GitHubClient]


def sync_repo(db: Session, payload: dict, github_client_factory: ClientFactory) -> None:
    repo = db.get(Repository, payload["repo_id"])
    if repo is None:
        logger.info("Repository %s no longer exists; skipping sync", payload["repo_id"])
        return
    with closing(github_client_factory()) as github:
        backfill_repo(db, github, repo)


HANDLERS = {"sync_repo": sync_repo}


def run_once(session_factory: Callable[[], Session], github_client_factory: ClientFactory) -> bool:
    with session_factory() as db:
        job = claim_next(db)
        if job is None:
            return False

        started = time.monotonic()
        job_id, job_type, attempt = job.id, job.type, job.attempts
        handler = HANDLERS.get(job_type)
        error = None
        if handler is None:
            error = f"Unknown job type: {job_type}"
        else:
            try:
                handler(db, job.payload, github_client_factory)
            except Exception as exc:
                db.rollback()
                error = str(exc)
                logger.exception("Job %s (%s) raised an exception", job_id, job_type)

        # A stale claim may have been requeued and picked up by another worker.
        current = db.get(IngestJob, job_id, with_for_update=True, populate_existing=True)
        if current is None or current.status != "running" or current.attempts != attempt:
            result = "claim expired"
        elif error is None:
            mark_done(db, current)
            result = "done"
        else:
            mark_failed(db, current, error, retry=handler is not None)
            result = current.status

        logger.info(
            "job_id=%s type=%s result=%s duration=%.3fs",
            job_id,
            job_type,
            result,
            time.monotonic() - started,
        )
        return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    next_recovery = 0.0
    try:
        while True:
            if time.monotonic() >= next_recovery:
                with SessionLocal() as db:
                    recovered = requeue_stale(db)
                if recovered:
                    logger.info("Requeued %s stale jobs", recovered)
                next_recovery = time.monotonic() + 60
            if not run_once(SessionLocal, get_github_client):
                time.sleep(2)
    except KeyboardInterrupt:
        logger.info("Worker stopped")


if __name__ == "__main__":
    main()
