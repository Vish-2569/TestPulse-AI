from unittest.mock import patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.github_client import GitHubError
from app.models import Job, Repository, WorkflowRun
from app.services.backfill import backfill_repo
from app.worker import run_once


def _write_counts(summary):
    return {key: summary[key] for key in ("runs_inserted", "runs_updated", "jobs_upserted")}


@pytest.fixture
def repo_url(client):
    response = client.post("/api/repos", json={"owner": "Vish-2569", "name": "testpulse-demo"})
    assert response.status_code == 201
    return f"/api/repos/{response.json()['id']}"


@pytest.fixture
def sync(client, repo_url, clean_db, fake_github):
    sessions = sessionmaker(clean_db)
    synced_once = False

    def process():
        nonlocal synced_once
        if synced_once:
            # Finish prior follow-ups only when another sync needs the queue.
            # Read-only checks only need the completed sync, not downstream ingestion.
            while run_once(sessions, lambda: fake_github):
                pass
        response = client.post(f"{repo_url}/sync")
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        summary = {}

        # Keep testing the real backfill summary now that the API only returns a job ID.
        def record_summary(*args):
            summary.update(backfill_repo(*args))
            return summary

        with patch("app.worker.backfill_repo", side_effect=record_summary):
            assert run_once(sessions, lambda: fake_github)
        job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
        assert job["status"] == "done"
        synced_once = True
        return _write_counts(summary)

    return process


@pytest.fixture
def synced(sync, fake_github):
    summary = sync()
    # These refresh tests exercise updates to all previously completed runs.
    for run in fake_github.runs:
        if run["status"] == "completed":
            run["updated_at"] = run["created_at"].replace("12:00:00", "12:03:00")
    return summary


def _counts(engine):
    with engine.connect() as connection:
        return tuple(
            connection.scalar(select(func.count()).select_from(model))
            for model in (WorkflowRun, Job)
        )


def test_sync_inserts_runs_and_jobs(synced, clean_db):
    assert synced == {"runs_inserted": 3, "runs_updated": 0, "jobs_upserted": 4}
    assert _counts(clean_db) == (3, 4)


def test_sync_twice_is_idempotent(sync, synced, clean_db):
    assert sync() == {"runs_inserted": 0, "runs_updated": 3, "jobs_upserted": 4}
    assert _counts(clean_db) == (3, 4)


def test_in_progress_jobs_are_not_fetched(synced, fake_github):
    assert sorted(fake_github.job_calls) == [1, 2]


def test_sync_updates_in_progress_run(client, repo_url, sync, synced, fake_github):
    before = client.get(f"{repo_url}/runs").json()["items"][0]
    assert before["status"] == "in_progress"
    fake_github.runs[0].update(
        status="completed", conclusion="failure", updated_at="2026-01-03T12:05:10Z"
    )
    assert sync() == {"runs_inserted": 0, "runs_updated": 3, "jobs_upserted": 6}
    after = client.get(f"/api/runs/{before['id']}").json()
    assert after["status"] == "completed"
    assert after["conclusion"] == "failure"
    assert after["duration_seconds"] == 300
    assert len(after["jobs"]) == 2


def test_failed_step_is_recorded(synced, clean_db):
    with Session(clean_db) as db:
        failed = db.scalars(select(Job).where(Job.conclusion == "failure")).one()
        assert failed.failed_step == "Run pytest"
        assert db.get(WorkflowRun, failed.run_id).github_run_id == 2
        assert all(
            job.failed_step is None
            for job in db.scalars(select(Job).where(Job.conclusion == "success"))
        )


def test_duration_only_for_completed_runs(synced, clean_db):
    with Session(clean_db) as db:
        runs = {run.github_run_id: run for run in db.scalars(select(WorkflowRun))}
        assert runs[1].duration_s == 120
        assert runs[1].completed_at.utcoffset() is not None
        assert runs[3].completed_at is None
        assert runs[3].duration_s is None


def test_list_runs_filters_and_orders_newest_first(client, repo_url, synced):
    def ids(**params):
        response = client.get(f"{repo_url}/runs", params=params)
        assert response.status_code == 200
        return [run["github_run_id"] for run in response.json()["items"]]

    assert ids() == [3, 2, 1]
    assert ids(branch="main") == [3, 1]
    assert ids(branch="scenario/timeout") == [2]
    assert ids(conclusion="failure") == [2]
    assert ids(status="in_progress") == [3]
    assert ids(branch="main", status="completed") == [1]
    assert ids(page_size=1, page=2) == [2]
    assert client.get(f"{repo_url}/runs?page_size=101").status_code == 422


def test_run_detail_includes_jobs_and_unknown_id_returns_404(client, repo_url, synced):
    run = client.get(f"{repo_url}/runs?conclusion=success").json()["items"][0]
    response = client.get(f"/api/runs/{run['id']}")
    assert response.status_code == 200
    detail = response.json()
    assert detail["workflow_name"] == "CI"
    assert {job["name"] for job in detail["jobs"]} == {"frontend", "backend"}
    assert all(job["run_id"] == run["id"] for job in detail["jobs"])
    assert client.get("/api/runs/999999").status_code == 404


def test_deleting_repo_cascades_to_runs_and_jobs(client, repo_url, synced, clean_db):
    assert _counts(clean_db) == (3, 4)
    assert client.delete(repo_url).status_code == 204
    assert _counts(clean_db) == (0, 0)


def test_sync_unknown_repo_returns_404(client):
    assert client.post("/api/repos/999999/sync").status_code == 404


def test_github_error_rolls_back_partial_sync(client, repo_url, fake_github, clean_db):
    response = client.post(f"{repo_url}/sync")
    assert response.status_code == 202
    with patch.object(fake_github, "list_run_jobs", side_effect=GitHubError(403, "Forbidden")):
        assert run_once(sessionmaker(clean_db), lambda: fake_github)
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["status"] == "queued"
    assert job["last_error"] == "Forbidden"
    assert _counts(clean_db) == (0, 0)


def test_backfill_paginates_and_stops_at_max_runs(repo_url, fake_github, clean_db):
    template = fake_github.runs[0]
    fake_github.runs = [{**template, "id": number} for number in range(102)]
    with Session(clean_db) as db:
        repo = db.scalars(select(Repository)).one()
        summary = backfill_repo(db, fake_github, repo, max_runs=101)
        assert summary["api_calls"] == 2
        assert summary["runs_skipped"] == 0
        result = _write_counts(summary)
    assert result == {"runs_inserted": 101, "runs_updated": 0, "jobs_upserted": 0}
    assert _counts(clean_db) == (101, 0)


def _run_numbers(engine) -> dict[int, int | None]:
    with engine.connect() as connection:
        rows = connection.execute(select(WorkflowRun.github_run_id, WorkflowRun.run_number))
        return dict(rows.tuples().all())


def test_sync_stores_github_run_number(synced, clean_db):
    # The fake GitHub numbers runs 1, 2, 3 as #21, #22, #23.
    assert _run_numbers(clean_db) == {1: 21, 2: 22, 3: 23}


def test_unchanged_runs_without_a_number_get_one_without_extra_calls(clean_db, fake_github):
    for run in fake_github.runs:
        run.update(status="completed", conclusion=run["conclusion"] or "success")
    with Session(clean_db) as db:
        repo = Repository(github_id=123456789, owner="Vish-2569", name="testpulse-demo")
        db.add(repo)
        db.commit()
        backfill_repo(db, fake_github, repo)
        # Runs stored before run_number existed.
        db.execute(WorkflowRun.__table__.update().values(run_number=None))
        db.commit()
        calls = fake_github.request_count
        summary = backfill_repo(db, fake_github, repo)
    assert _run_numbers(clean_db) == {1: 21, 2: 22, 3: 23}
    # Still one list request, every run skipped, no job requests: the page carries the number.
    assert fake_github.request_count - calls == 1
    assert summary["runs_skipped"] == 3 and summary["runs_updated"] == 0
