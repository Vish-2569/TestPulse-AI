from datetime import datetime, timedelta

import pytest
import respx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.github_client import GitHubClient
from app.models import IngestJob, Job, Repository, WorkflowRun
from app.queue import claim_next, enqueue
from app.services.backfill import backfill_repo
from app.worker import enqueue_reconcile, reconcile_due, run_once
from tests.db_clock import db_time


@pytest.fixture
def db(clean_db):
    with Session(clean_db) as session:
        yield session


@pytest.fixture
def repo(db):
    repository = Repository(github_id=123456789, owner="Vish-2569", name="testpulse-demo")
    db.add(repository)
    db.commit()
    return repository


@pytest.fixture
def completed(fake_github):
    fake_github.runs[0].update(status="completed", conclusion="success")
    return fake_github


def test_unchanged_sync_skips_every_completed_run(db, repo, completed):
    backfill_repo(db, completed, repo)
    completed.job_calls.clear()
    summary = backfill_repo(db, completed, repo)
    assert completed.job_calls == []
    assert summary == {
        "runs_inserted": 0,
        "runs_updated": 0,
        "runs_skipped": len(completed.runs),
        "jobs_upserted": 0,
        "api_calls": 1,
    }


def test_changed_timestamp_refetches_only_that_run(db, repo, completed):
    backfill_repo(db, completed, repo)
    completed.job_calls.clear()
    changed = completed.runs[1]
    changed["updated_at"] = "2026-01-02T12:07:10Z"
    summary = backfill_repo(db, completed, repo)
    assert completed.job_calls == [changed["id"]]
    assert summary["runs_skipped"] == 2
    assert summary["runs_updated"] == 1
    stored = db.scalar(select(WorkflowRun).where(WorkflowRun.github_run_id == changed["id"]))
    assert stored.github_updated_at == datetime.fromisoformat(changed["updated_at"])


def test_completed_run_without_jobs_is_not_skipped(db, repo, completed):
    backfill_repo(db, completed, repo)
    run_id = db.scalar(select(WorkflowRun.id).where(WorkflowRun.github_run_id == 1))
    db.execute(delete(Job).where(Job.run_id == run_id))
    db.commit()
    completed.job_calls.clear()
    backfill_repo(db, completed, repo)
    assert completed.job_calls == [1]


def test_unchanged_first_page_stops_paging(db, repo, completed):
    template = completed.runs[0]
    completed.runs = [{**template, "id": number} for number in range(105, 0, -1)]
    initial = backfill_repo(db, completed, repo, max_runs=105)
    assert initial["runs_inserted"] == 105
    assert completed.run_pages == [1, 2]
    completed.run_pages.clear()
    completed.job_calls.clear()
    summary = backfill_repo(db, completed, repo, max_runs=105)
    assert completed.run_pages == [1]
    assert completed.job_calls == []
    assert summary["runs_skipped"] == 100
    assert summary["api_calls"] == 1


def test_api_calls_are_per_sync_and_in_progress_runs_are_tracked(db, repo, fake_github):
    fake_github.get_repo(repo.owner, repo.name)
    before = fake_github.request_count
    summary = backfill_repo(db, fake_github, repo)
    assert summary["api_calls"] == fake_github.request_count - before == 3
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.status == "in_progress"))
    assert run.github_updated_at == datetime.fromisoformat(fake_github.runs[0]["updated_at"])
    assert run.completed_at is None
    second = backfill_repo(db, fake_github, repo)
    assert second["runs_updated"] == 1
    assert second["runs_skipped"] == 2
    assert second["api_calls"] == 1


def test_reconcile_due_at_startup_and_interval_boundary():
    assert reconcile_due(None, 0, 600)
    assert not reconcile_due(10, 609, 600)
    assert reconcile_due(10, 610, 600)
    assert reconcile_due(10, 611, 600)


def test_reconcile_queues_each_repository_only_once(db, repo):
    other = Repository(github_id=234, owner="example", name="second")
    db.add(other)
    db.commit()
    assert enqueue_reconcile(db) == 2
    assert enqueue_reconcile(db) == 0
    assert claim_next(db).status == "running"
    assert enqueue_reconcile(db) == 0
    jobs = db.scalars(select(IngestJob)).all()
    assert len(jobs) == 2
    assert {job.payload["repo_id"] for job in jobs} == {repo.id, other.id}
    assert all(job.type == "sync_repo" for job in jobs)


RATE_LIMIT_WAIT = timedelta(minutes=30)


@pytest.fixture
def reset_at(app_clock):
    # GitHub's reset, 30 minutes after the (frozen) app clock.
    return app_clock.now + RATE_LIMIT_WAIT


def _assert_deferred(db, job, reset_at, attempts, window):
    db.refresh(job)
    assert job.status == "queued"
    # The wait is scheduled on the database clock: now() during the deferral + 30 minutes.
    started, finished = window
    assert started + RATE_LIMIT_WAIT <= job.run_after <= finished + RATE_LIMIT_WAIT
    assert job.attempts == attempts
    assert job.last_error == f"rate limited until {reset_at.isoformat()}"
    assert job.finished_at is None
    assert job.locked_at is None
    assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 0
    assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_low_budget_defers_without_counting_attempt(
    db, clean_db, repo, fake_github, reset_at, monkeypatch
):
    monkeypatch.setattr(get_settings(), "RATE_LIMIT_FLOOR", 100)
    job = enqueue(db, "sync_repo", {"repo_id": repo.id})
    job.attempts = 2
    db.commit()
    fake_github.rate_limit_remaining = 99
    fake_github.rate_limit_reset = int(reset_at.timestamp())
    started = db_time(db)
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    window = (started, db_time(db))
    assert fake_github.request_count == 0
    _assert_deferred(db, job, reset_at, attempts=2, window=window)


@pytest.mark.parametrize("status_code", [403, 429])
def test_exhausted_response_rolls_back_partial_sync(
    db, clean_db, repo, fake_github, reset_at, status_code
):
    job = enqueue(db, "sync_repo", {"repo_id": repo.id})
    base_url = "https://api.github.test"
    runs_url = f"{base_url}/repos/{repo.owner}/{repo.name}/actions/runs"
    with respx.mock:
        respx.get(runs_url).respond(200, json={"total_count": 3, "workflow_runs": fake_github.runs})
        respx.get(f"{runs_url}/2/jobs").respond(
            status_code,
            json={"message": "API rate limit exceeded"},
            headers={
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(int(reset_at.timestamp())),
            },
        )
        started = db_time(db)
        assert run_once(sessionmaker(clean_db), lambda: GitHubClient(None, base_url))
        window = (started, db_time(db))
    _assert_deferred(db, job, reset_at, attempts=0, window=window)


@pytest.mark.parametrize(
    "skew", [timedelta(hours=-2), timedelta(hours=2)], ids=["app-behind", "app-ahead"]
)
def test_rate_limit_deferral_ignores_app_clock_skew(
    db, clean_db, repo, fake_github, app_clock, monkeypatch, skew
):
    """The app clock is 2 h off the database clock; GitHub agrees with the app clock.

    The job must still wait exactly the 30 minutes GitHub asked for, on the database clock.
    Scheduling the absolute reset time instead would make it due at once (app behind) or
    2.5 h late (app ahead).
    """
    monkeypatch.setattr(get_settings(), "RATE_LIMIT_FLOOR", 100)
    app_clock.now = db_time(db) + skew
    fake_github.rate_limit_remaining = 99
    fake_github.rate_limit_reset = int((app_clock.now + RATE_LIMIT_WAIT).timestamp())
    job = enqueue(db, "sync_repo", {"repo_id": repo.id})
    started = db_time(db)
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    finished = db_time(db)
    db.refresh(job)
    assert job.status == "queued"
    # Second-level tolerance: the reset header is a whole-second epoch.
    tolerance = timedelta(seconds=1)
    assert started + RATE_LIMIT_WAIT - tolerance <= job.run_after
    assert job.run_after <= finished + RATE_LIMIT_WAIT + tolerance
    assert claim_next(db) is None
