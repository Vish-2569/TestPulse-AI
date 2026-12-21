"""Worker heartbeats: proof of life that readiness and the dashboard can check.

A background thread updates the row every WORKER_HEARTBEAT_SECONDS (default 15 s), so a long job
does not make the worker look dead. Times come from the database clock, like the job queue.
"""

import logging
import os
import socket
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import WorkerHeartbeat

logger = logging.getLogger(__name__)
WorkerStatus = Literal["ok", "stale", "never_seen"]


class Heartbeat:
    def __init__(self, session_factory: Callable[[], Session], interval_seconds: float) -> None:
        self.session_factory = session_factory
        self.interval = interval_seconds
        self.worker_id = str(uuid.uuid4())
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self.session_factory() as db:
            # Keep the table small: forget workers that stopped more than a week ago.
            db.execute(
                delete(WorkerHeartbeat).where(
                    WorkerHeartbeat.stopped_at < func.now() - func.make_interval(0, 0, 1)
                )
            )
            db.add(
                WorkerHeartbeat(
                    worker_id=self.worker_id,
                    hostname=socket.gethostname()[:255],
                    pid=os.getpid(),
                    started_at=func.now(),
                    last_seen_at=func.now(),
                )
            )
            db.commit()
        self._thread = threading.Thread(target=self._run, name="heartbeat", daemon=True)
        self._thread.start()
        logger.info("Worker %s started (heartbeat every %ss)", self.worker_id, self.interval)

    def beat(self) -> None:
        with self.session_factory() as db:
            db.execute(
                update(WorkerHeartbeat)
                .where(WorkerHeartbeat.worker_id == self.worker_id)
                .values(last_seen_at=func.now())
            )
            db.commit()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.beat()
            except Exception:
                # A database blip must not kill the thread; the next beat retries.
                logger.warning("Heartbeat failed; retrying in %ss", self.interval, exc_info=True)

    def stop(self) -> None:
        """Stop beating and mark the worker stopped (a clean shutdown)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + 5)
        with self.session_factory() as db:
            db.execute(
                update(WorkerHeartbeat)
                .where(WorkerHeartbeat.worker_id == self.worker_id)
                .values(last_seen_at=func.now(), stopped_at=func.now())
            )
            db.commit()
        logger.info("Worker %s stopped", self.worker_id)


def worker_status(db: Session, stale_after_seconds: int) -> dict:
    """The newest running worker's state; "stale" also covers a worker that stopped."""
    row = db.execute(
        select(
            WorkerHeartbeat.worker_id,
            WorkerHeartbeat.hostname,
            WorkerHeartbeat.pid,
            WorkerHeartbeat.last_seen_at,
            WorkerHeartbeat.stopped_at,
            func.extract("epoch", func.now() - WorkerHeartbeat.last_seen_at).label("age"),
        )
        .order_by(
            WorkerHeartbeat.stopped_at.is_(None).desc(),
            WorkerHeartbeat.last_seen_at.desc(),
        )
        .limit(1)
    ).one_or_none()
    if row is None:
        return {"status": "never_seen", "last_seen_at": None, "age_seconds": None}
    fresh = row.stopped_at is None and float(row.age) <= stale_after_seconds
    last_seen: datetime = row.last_seen_at
    return {
        "status": "ok" if fresh else "stale",
        "last_seen_at": last_seen,
        "age_seconds": round(float(row.age), 1),
        "worker_id": row.worker_id,
        "hostname": row.hostname,
        "pid": row.pid,
        "stopped": row.stopped_at is not None,
    }
