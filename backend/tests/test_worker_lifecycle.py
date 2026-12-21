"""Worker heartbeat and graceful shutdown: no job is ever left stuck in "running"."""

import signal
import threading
import time

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app import models, worker
from app.heartbeat import Heartbeat
from app.queue import enqueue, requeue_stale


@pytest.fixture
def factory(clean_db):
    return sessionmaker(clean_db, expire_on_commit=False)


def wait_until(condition, timeout=10.0, what="condition"):
    """Poll a real state with a deadline (no fixed sleeps in the assertions)."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def heartbeats(factory):
    with factory() as db:
        return db.scalars(select(models.WorkerHeartbeat)).all()


def jobs(factory):
    with factory() as db:
        return db.scalars(select(models.IngestJob).order_by(models.IngestJob.id)).all()


def start_worker(factory, fake_github, stop, heartbeat_seconds=0.1):
    thread = threading.Thread(
        target=worker.run_worker,
        args=(stop, factory, lambda: fake_github),
        kwargs={"heartbeat_seconds": heartbeat_seconds, "idle_wait": 0.02},
        daemon=True,
    )
    thread.start()
    return thread


def test_heartbeat_records_the_worker_and_advances_while_idle(factory):
    beat = Heartbeat(factory, interval_seconds=0.05)
    beat.start()
    try:
        (row,) = heartbeats(factory)
        assert row.pid > 0 and row.hostname and row.stopped_at is None
        first = row.last_seen_at
        wait_until(lambda: heartbeats(factory)[0].last_seen_at > first, what="a new heartbeat")
    finally:
        beat.stop()
    (row,) = heartbeats(factory)
    assert row.stopped_at is not None


def test_heartbeat_keeps_beating_during_a_long_job(factory, fake_github, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    seen_during_job = []

    def long_job(db, payload, client_factory):
        started.set()
        (row,) = heartbeats(factory)
        before = row.last_seen_at
        # The job keeps the main loop busy; the heartbeat thread must still advance the row.
        wait_until(lambda: heartbeats(factory)[0].last_seen_at > before, what="a beat mid-job")
        seen_during_job.append(True)
        release.wait(10)

    monkeypatch.setitem(worker.HANDLERS, "long_job", long_job)
    with factory() as db:
        enqueue(db, "long_job", {})
    stop = threading.Event()
    thread = start_worker(factory, fake_github, stop)
    assert started.wait(10)
    wait_until(lambda: seen_during_job == [True], what="the job to see a heartbeat")
    stop.set()
    release.set()
    thread.join(10)
    assert not thread.is_alive()


def test_graceful_shutdown_finishes_the_current_job(factory, fake_github, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_job(db, payload, client_factory):
        started.set()
        release.wait(10)

    monkeypatch.setitem(worker.HANDLERS, "slow_job", slow_job)
    with factory() as db:
        enqueue(db, "slow_job", {})
        enqueue(db, "slow_job", {})
    stop = threading.Event()
    thread = start_worker(factory, fake_github, stop)
    assert started.wait(10)
    stop.set()  # what the first Ctrl+C / SIGTERM does
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    first, second = jobs(factory)
    # The running job finished; the next one was not started.
    assert (first.status, second.status) == ("done", "queued")
    assert not [job for job in jobs(factory) if job.status == "running"]
    (row,) = heartbeats(factory)
    assert row.stopped_at is not None


def test_forced_shutdown_puts_the_interrupted_job_back(factory, fake_github, monkeypatch):
    def interrupted_job(db, payload, client_factory):
        # What a second Ctrl+C raises in the middle of a job.
        raise KeyboardInterrupt

    monkeypatch.setitem(worker.HANDLERS, "interrupted_job", interrupted_job)
    with factory() as db:
        enqueue(db, "interrupted_job", {})
    stop = threading.Event()
    thread = start_worker(factory, fake_github, stop)
    thread.join(10)
    assert not thread.is_alive()
    (job,) = jobs(factory)
    assert (job.status, job.attempts, job.locked_at) == ("queued", 0, None)
    assert "Interrupted by a worker shutdown" in job.last_error
    (row,) = heartbeats(factory)
    assert row.stopped_at is not None


def test_signals_stop_after_the_current_job_and_a_second_one_forces(monkeypatch):
    installed = {}
    monkeypatch.setattr(
        worker.signal, "signal", lambda sig, handler: installed.setdefault(sig, handler)
    )
    stop = threading.Event()
    worker.install_signal_handlers(stop)
    assert signal.SIGINT in installed and signal.SIGTERM in installed
    handler = installed[signal.SIGTERM]
    handler(signal.SIGTERM, None)
    assert stop.is_set()
    with pytest.raises(KeyboardInterrupt):
        installed[signal.SIGINT](signal.SIGINT, None)


def test_a_stale_claim_from_a_crashed_worker_is_still_recovered(factory):
    # A crash (no clean shutdown) leaves a running job; requeue_stale still recovers it.
    with factory() as db:
        job = enqueue(db, "sync_repo", {"repo_id": 1})
        db.execute(
            text(
                "UPDATE ingest_jobs SET status = 'running', attempts = 1, "
                "locked_at = now() - interval '1 hour' WHERE id = :id"
            ),
            {"id": job.id},
        )
        db.commit()
        assert requeue_stale(db) == 1
    with Session(factory.kw["bind"]) as db:
        assert db.get(models.IngestJob, job.id).status == "queued"
