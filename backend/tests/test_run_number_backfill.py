"""Newly added run fields (run_number) are filled for runs stored before they existed."""

import sys
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import Repository, WorkflowRun
from app.services.backfill import backfill_missing_fields, backfill_repo
from scripts import backfill_run_numbers

START = datetime(2026, 1, 1, tzinfo=UTC)


def github_run(run_id: int) -> dict:
    """A completed GitHub run; larger ids are newer. GitHub numbers this run #(1000 + id)."""
    created = START + timedelta(minutes=run_id)
    stamp = lambda moment: moment.isoformat().replace("+00:00", "Z")
    return {
        "id": run_id,
        "run_number": 1000 + run_id,
        "run_attempt": 1,
        "name": "CI",
        "workflow_name": "CI",
        "head_sha": f"{run_id:040x}",
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "created_at": stamp(created),
        "run_started_at": stamp(created + timedelta(seconds=5)),
        "updated_at": stamp(created + timedelta(seconds=65)),
    }


@pytest.fixture
def stored(clean_db, fake_github):
    """`count` runs synced once (GitHub lists them newest first). Sessions close afterwards,
    so the next test's TRUNCATE is never blocked by an open transaction."""
    sessions: list[Session] = []

    def build(count: int, *, max_runs: int = 300):
        fake_github.runs = [github_run(run_id) for run_id in range(count, 0, -1)]
        db = Session(clean_db, expire_on_commit=False)
        sessions.append(db)
        repo = Repository(github_id=123456789, owner="Vish-2569", name="testpulse-demo")
        db.add(repo)
        db.commit()
        backfill_repo(db, fake_github, repo, max_runs=max_runs)
        return db, repo

    yield build
    for db in sessions:
        db.close()


def numbers(db, repo) -> dict[tuple[int, int], int | None]:
    rows = db.execute(
        select(WorkflowRun.github_run_id, WorkflowRun.run_attempt, WorkflowRun.run_number).where(
            WorkflowRun.repo_id == repo.id
        )
    )
    return {(run_id, attempt): number for run_id, attempt, number in rows}


def erase(db, repo, *run_ids):
    condition = (
        WorkflowRun.github_run_id.in_(run_ids) if run_ids else WorkflowRun.repo_id == repo.id
    )
    db.execute(update(WorkflowRun).where(condition).values(run_number=None))
    db.commit()


# ----------------------------------------------------------------------------- incremental sync


def test_sync_fills_null_numbers_of_unchanged_runs_including_older_attempts(stored, fake_github):
    db, repo = stored(3)
    # An older attempt of run 2: GitHub lists only a run's latest attempt.
    db.add(
        WorkflowRun(
            repo_id=repo.id,
            github_run_id=2,
            run_attempt=2,
            workflow_name="CI",
            head_sha="0" * 40,
            event="push",
            status="completed",
            created_at=START,
        )
    )
    db.commit()
    erase(db, repo)
    calls = fake_github.request_count
    summary = backfill_repo(db, fake_github, repo)
    assert numbers(db, repo) == {(3, 1): 1003, (2, 1): 1002, (2, 2): 1002, (1, 1): 1001}
    # Nothing else changed: every run skipped, no job requests, one list request.
    assert (summary["runs_skipped"], summary["runs_updated"], summary["jobs_upserted"]) == (3, 0, 0)
    assert fake_github.request_count - calls == 1


def test_sync_keeps_paging_past_unchanged_pages_while_numbers_are_missing(stored, fake_github):
    db, repo = stored(120)
    erase(db, repo, *range(1, 21))  # the 20 oldest runs: all on page 2 of 100
    calls = fake_github.request_count
    backfill_repo(db, fake_github, repo, max_runs=300)
    assert fake_github.run_pages[-2:] == [1, 2] and fake_github.request_count - calls == 2
    assert None not in numbers(db, repo).values()
    # Once nothing is missing, an unchanged first page ends the sync again.
    calls = fake_github.request_count
    backfill_repo(db, fake_github, repo, max_runs=300)
    assert fake_github.request_count - calls == 1


def test_an_update_never_erases_a_known_number(stored, fake_github):
    db, repo = stored(2)
    changed = fake_github.runs[0]
    changed["updated_at"] = (START + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    del changed["run_number"]  # a payload without the field
    summary = backfill_repo(db, fake_github, repo)
    assert summary["runs_updated"] == 1
    assert numbers(db, repo)[(2, 1)] == 1002


# ----------------------------------------------------------------------------- one-off script


def test_nothing_missing_makes_no_request(stored, fake_github):
    db, repo = stored(5)
    calls = fake_github.request_count
    report = backfill_missing_fields(db, fake_github, repo)
    assert report == {"missing": 0, "updated": 0, "api_calls": 0, "remaining": 0}
    assert fake_github.request_count == calls


def test_gaps_on_the_newest_page_need_one_request(stored, fake_github):
    db, repo = stored(25)
    erase(db, repo, 25, 24, 20)  # all on page 1 (runs 25-16)
    report = backfill_missing_fields(db, fake_github, repo, per_page=10)
    assert report == {"missing": 3, "updated": 3, "api_calls": 1, "remaining": 0}
    assert fake_github.run_pages[-1] == 1
    assert None not in numbers(db, repo).values()


def test_reads_only_as_many_pages_as_the_oldest_gap_needs(stored, fake_github):
    db, repo = stored(25)
    erase(db, repo, 24, 12)  # pages 1 and 2 of 10; page 3 is never needed
    calls = fake_github.request_count
    report = backfill_missing_fields(db, fake_github, repo, per_page=10)
    assert report["updated"] == 2 and report["api_calls"] == 2
    assert fake_github.run_pages[-2:] == [1, 2] and fake_github.request_count - calls == 2


def test_runs_gone_from_github_are_reported_and_paging_stops(stored, fake_github):
    db, repo = stored(25)
    erase(db, repo, 22, 3)
    # Run 3 was deleted on GitHub; the list ends before it can ever be found.
    fake_github.runs = [run for run in fake_github.runs if run["id"] != 3]
    report = backfill_missing_fields(db, fake_github, repo, per_page=10)
    assert report == {"missing": 2, "updated": 1, "api_calls": 3, "remaining": 1}


def test_stops_once_a_page_is_older_than_every_gap(stored, fake_github):
    db, repo = stored(25)
    erase(db, repo, 20)
    # The run was deleted on GitHub, but page 1 (runs 25-15) already reaches older runs.
    fake_github.runs = [run for run in fake_github.runs if run["id"] != 20]
    report = backfill_missing_fields(db, fake_github, repo, per_page=10)
    assert (report["api_calls"], report["updated"], report["remaining"]) == (1, 0, 1)


def test_dry_run_writes_nothing_and_github_is_only_read(stored, fake_github):
    db, repo = stored(5)
    erase(db, repo)
    jobs_before, downloads_before = list(fake_github.job_calls), list(fake_github.downloads)
    report = backfill_missing_fields(db, fake_github, repo, dry_run=True)
    assert (report["missing"], report["updated"], report["remaining"]) == (5, 5, 0)
    assert set(numbers(db, repo).values()) == {None}
    # Only the runs list was requested: no jobs, artifacts or logs.
    assert fake_github.job_calls == jobs_before and fake_github.downloads == downloads_before
    assert fake_github.log_downloads == [] and fake_github.artifact_calls == []


def test_cli_reports_rows_updated(stored, fake_github, clean_db, monkeypatch, capsys):
    db, repo = stored(4)
    erase(db, repo, 4, 1)
    monkeypatch.setattr(backfill_run_numbers, "SessionLocal", sessionmaker(clean_db))
    monkeypatch.setattr(backfill_run_numbers, "get_github_client", lambda: fake_github)
    monkeypatch.setattr(sys, "argv", ["backfill_run_numbers"])

    backfill_run_numbers.main(["--dry-run"])
    out = capsys.readouterr().out
    assert "Vish-2569/testpulse-demo: 2 rows missing, would update 2" in out
    assert "Would update 2 rows with 1 API calls" in out
    db.expire_all()
    assert numbers(db, repo)[(4, 1)] is None

    backfill_run_numbers.main([])
    assert "Updated 2 rows with 1 API calls" in capsys.readouterr().out
    db.expire_all()
    assert numbers(db, repo)[(4, 1)] == 1004 and numbers(db, repo)[(1, 1)] == 1001

    backfill_run_numbers.main([])
    assert "Updated 0 rows with 0 API calls" in capsys.readouterr().out
