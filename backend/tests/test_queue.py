from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import IngestJob, WorkflowRun
from app.queue import claim_next, enqueue, mark_done, mark_failed, requeue_stale
from app.worker import run_once

REPO = {"owner": "Vish-2569", "name": "testpulse-demo"}


@pytest.fixture
def db(clean_db):
    with Session(clean_db) as session:
        yield session


@pytest.fixture
def repo_id(client):
    response = client.post("/api/repos", json=REPO)
    assert response.status_code == 201
    return response.json()["id"]


def test_enqueue_defaults(db):
    job = enqueue(db, "sync_repo", {"repo_id": 42})
    assert job.status == "queued"
    assert job.attempts == 0
    assert job.max_attempts == 5
    assert job.payload == {"repo_id": 42}
    assert job.run_after is not None


def test_claim_oldest_due_job(db):
    first = enqueue(db, "first", {})
    enqueue(db, "second", {})
    claimed = claim_next(db)
    assert claimed.id == first.id
    assert claimed.status == "running"
    assert claimed.attempts == 1
    assert claimed.locked_at is not None


def test_claim_ignores_future_jobs(db):
    job = enqueue(db, "later", {})
    job.run_after = func.now() + timedelta(hours=1)
    db.commit()
    assert claim_next(db) is None


def test_claim_skips_locked_row(db, clean_db):
    first = enqueue(db, "first", {})
    second = enqueue(db, "second", {})
    db.execute(select(IngestJob).where(IngestJob.id == first.id).with_for_update())
    with Session(clean_db) as other:
        other.execute(text("SET LOCAL lock_timeout = '2s'"))
        assert claim_next(other).id == second.id
    db.rollback()
    assert claim_next(db).id == first.id


def test_failure_requeues_with_backoff(db):
    enqueue(db, "sync_repo", {})
    job = claim_next(db)
    now = db.scalar(select(func.now()))
    mark_failed(db, job, "timeout" * 500)
    assert job.status == "queued"
    assert job.run_after == now + timedelta(seconds=20)
    assert job.last_error == ("timeout" * 500)[:2000]
    assert job.locked_at is None
    assert claim_next(db) is None


def test_final_failure_does_not_retry(db):
    job = enqueue(db, "sync_repo", {})
    job.max_attempts = 1
    db.commit()
    claimed = claim_next(db)
    mark_failed(db, claimed, "failed")
    assert claimed.status == "failed"
    assert claimed.last_error == "failed"
    assert claimed.finished_at is not None
    assert claim_next(db) is None


def test_requeue_stale_preserves_recent_claims(db):
    enqueue(db, "old", {})
    enqueue(db, "new", {})
    old = claim_next(db)
    recent = claim_next(db)
    old.locked_at = func.now() - timedelta(minutes=20)
    db.commit()
    assert requeue_stale(db) == 1
    assert old.status == "queued"
    assert old.locked_at is None
    assert recent.status == "running"
    assert claim_next(db).attempts == 2


def test_worker_syncs_repo(repo_id, clean_db, db, fake_github):
    factory = sessionmaker(clean_db)
    assert run_once(factory, lambda: fake_github) is True
    job = db.scalars(select(IngestJob).filter_by(type="sync_repo")).one()
    assert job.status == "done"
    assert job.finished_at is not None
    assert job.last_error is None
    assert (
        db.scalar(
            select(func.count()).select_from(WorkflowRun).where(WorkflowRun.repo_id == repo_id)
        )
        == 3
    )
    # Drain the follow-up jobs before checking for an idle worker: one ingest job per
    # completed run, one flaky-scoring job for the main-branch run, one grouping job for
    # the failed run and one clustering job because that grouping created a new group.
    for _ in range(5):
        assert run_once(factory, lambda: fake_github) is True
    assert run_once(factory, lambda: fake_github) is False


def test_unknown_type_fails_immediately(db, clean_db, fake_github):
    job = enqueue(db, "unknown", {})
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    db.refresh(job)
    assert job.status == "failed"
    assert job.attempts == 1
    assert job.finished_at is not None
    assert "unknown" in job.last_error
    assert claim_next(db) is None


def test_sync_deduplicates_queued_and_running_jobs(client, repo_id, db):
    url = f"/api/repos/{repo_id}/sync"
    mark_done(db, claim_next(db))
    first = client.post(url)
    second = client.post(url)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert first.json()["status"] == "queued"
    running = claim_next(db)
    assert client.post(url).json()["job_id"] == running.id == first.json()["job_id"]
    assert claim_next(db) is None


def test_get_job_status_and_missing_job(client, repo_id, db):
    job = db.scalars(select(IngestJob)).one()
    response = client.get(f"/api/jobs/{job.id}")
    assert response.status_code == 200
    data = response.json()
    assert data == {
        "id": job.id,
        "type": "sync_repo",
        "payload": {"repo_id": repo_id},
        "status": "queued",
        "attempts": 0,
        "last_error": None,
        "created_at": data["created_at"],
        "finished_at": None,
    }
    assert data["created_at"]
    assert client.get("/api/jobs/999999").status_code == 404


def test_only_new_connection_enqueues(client, repo_id, db):
    job = db.scalars(select(IngestJob)).one()
    assert job.type == "sync_repo"
    assert job.payload == {"repo_id": repo_id}
    mark_done(db, claim_next(db))
    assert client.post("/api/repos", json=REPO).status_code == 200
    assert db.scalar(select(func.count()).select_from(IngestJob)) == 1


def test_disconnected_repo_job_finishes_without_github(client, repo_id, db, clean_db):
    assert client.delete(f"/api/repos/{repo_id}").status_code == 204
    assert run_once(sessionmaker(clean_db), lambda: pytest.fail("Unexpected GitHub call"))
    assert db.scalars(select(IngestJob)).one().status == "done"
