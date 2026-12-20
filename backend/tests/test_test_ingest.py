from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import models
from app.config import get_settings
from app.queue import enqueue
from app.services.junit_ingest import InvalidArchive, extract_junit_files, ingest_run_tests
from app.worker import run_once
from tests.db_clock import db_time

FIXTURES = Path(__file__).parent / "fixtures" / "junit"
PY311 = "test-results-py3.11"
PY312 = "test-results-py3.12"


def archive(files):
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as zipped:
        for name, body in files.items():
            zipped.writestr(name, body)
    return data.getvalue()


def add_artifact(gh, name, data, *, expired=False, size=None):
    artifact_id = len(gh.archives) + 1
    gh.archives[artifact_id] = data
    gh.artifacts.setdefault(1, []).append(
        {
            "id": artifact_id,
            "name": name,
            "size_in_bytes": len(data) if size is None else size,
            "expired": expired,
        }
    )


def report(filename):
    return archive({"junit.xml": (FIXTURES / filename).read_bytes()})


@pytest.fixture
def db(clean_db):
    with Session(clean_db) as session:
        yield session


@pytest.fixture
def repo(db):
    repository = models.Repository(github_id=123456789, owner="Vish-2569", name="testpulse-demo")
    db.add(repository)
    db.commit()
    return repository


@pytest.fixture
def run(db, repo):
    workflow = models.WorkflowRun(
        repo_id=repo.id,
        github_run_id=1,
        created_at=datetime.now(UTC),
        workflow_name="CI",
        head_sha="a" * 40,
        event="push",
        status="completed",
    )
    db.add(workflow)
    db.commit()
    return workflow


@pytest.fixture
def variants(fake_github):
    add_artifact(fake_github, PY311, report("main_all_passed.xml"))
    add_artifact(fake_github, PY312, report("main_flaky_failed.xml"))
    return fake_github


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_same_run_keeps_both_variants(db, variants, repo, run):
    summary = ingest_run_tests(db, variants, repo, run)
    assert summary == {
        "artifacts_found": 2,
        "artifacts_ingested": 2,
        "artifacts_skipped": 0,
        "tests_ingested": 18,
    }
    assert count(db, models.TestCase) == 9
    assert count(db, models.TestResult) == 18
    case = db.scalars(select(models.TestCase).filter_by(name="test_inventory_sync_is_flaky")).one()
    assert {(result.run_id, result.variant, result.status) for result in case.results} == {
        (run.id, PY311, "passed"),
        (run.id, PY312, "failed"),
    }
    assert run.tests_checked_at is not None
    for item in db.scalars(select(models.RunArtifact)):
        assert item.tests_ingested == 9
        assert item.status == "ingested"
        assert item.processed_at is not None


def test_repeat_ingest_never_fetches_checked_run_or_ingested_artifacts(db, variants, repo, run):
    ingest_run_tests(db, variants, repo, run)
    ingest_run_tests(db, variants, repo, run)
    assert variants.artifact_calls == [1]
    assert variants.downloads == [1, 2]
    run.tests_checked_at = None
    db.commit()
    assert ingest_run_tests(db, variants, repo, run)["artifacts_skipped"] == 2
    assert variants.downloads == [1, 2]
    assert count(db, models.RunArtifact) == 2
    assert count(db, models.TestResult) == 18


def test_bad_xml_rolls_back_only_its_artifact(db, fake_github, repo, run):
    broken = archive(
        {
            "one.xml": (FIXTURES / "vitest_frontend.xml").read_bytes(),
            "two.xml": b"<testsuite>",
        }
    )
    add_artifact(fake_github, PY311, broken)
    add_artifact(fake_github, PY312, report("main_all_passed.xml"))
    ingest_run_tests(db, fake_github, repo, run)
    bad, good = db.scalars(select(models.RunArtifact).order_by(models.RunArtifact.id)).all()
    assert bad.status == "failed" and bad.error
    assert good.status == "ingested"
    assert count(db, models.TestCase) == count(db, models.TestResult) == 9


def test_expired_and_oversized_artifacts_are_not_downloaded(db, fake_github, repo, run):
    add_artifact(fake_github, PY311, b"", expired=True)
    add_artifact(fake_github, PY312, b"", size=get_settings().ARTIFACT_MAX_BYTES + 1)
    summary = ingest_run_tests(db, fake_github, repo, run)
    assert summary["artifacts_skipped"] == 2
    expired, large = db.scalars(select(models.RunArtifact).order_by(models.RunArtifact.id)).all()
    assert expired.status == "expired"
    assert large.status == "skipped" and large.error
    assert not fake_github.downloads


def test_non_matching_artifact_ignored(db, fake_github, repo, run):
    add_artifact(fake_github, "coverage-report", report("main_all_passed.xml"))
    ingest_run_tests(db, fake_github, repo, run)
    assert not fake_github.downloads
    assert count(db, models.RunArtifact) == 0
    assert run.tests_checked_at is not None


def test_extract_filters_unsafe_non_xml_and_oversized_members():
    data = archive(
        {
            "../evil.xml": b"bad",
            "/abs.xml": b"bad",
            r"C:\abs.xml": b"bad",
            "file.txt": b"text",
            "large.xml": b"a" * 100,
            "sub/report.xml": b"safe",
            "last.xml": b"ok",
        }
    )
    assert extract_junit_files(data, max_member_bytes=4) == [
        ("sub/report.xml", b"safe"),
        ("last.xml", b"ok"),
    ]
    assert extract_junit_files(data, max_member_bytes=4, max_members=1) == [
        ("sub/report.xml", b"safe")
    ]
    with pytest.raises(InvalidArchive, match="ZIP"):
        extract_junit_files(b"bad archive")


def test_collection_error_survives_corrupt_neighbor(db, fake_github, repo, run):
    add_artifact(fake_github, PY311, report("missing_dependency.xml"))
    add_artifact(fake_github, PY312, b"bad archive")
    ingest_run_tests(db, fake_github, repo, run)
    result = db.scalars(select(models.TestResult)).one()
    assert result.status == "error"
    assert "babel" in result.failure_message
    assert db.scalar(select(models.RunArtifact.status).filter_by(name=PY312)) == "failed"


def test_worker_schedules_only_completed_unchecked_runs(db, clean_db, repo, variants):
    factory = sessionmaker(clean_db)
    enqueue(db, "sync_repo", {"repo_id": repo.id})
    assert run_once(factory, lambda: variants)
    completed = db.scalars(select(models.WorkflowRun.id).filter_by(status="completed")).all()
    jobs = select(models.IngestJob).filter_by(type="ingest_tests")
    assert sorted(job.payload["run_id"] for job in db.scalars(jobs)) == sorted(completed)
    assert len(completed) == 2
    for _ in completed:
        assert run_once(factory, lambda: variants)
    assert sorted(variants.artifact_calls) == [1, 2]
    assert count(db, models.TestResult) == 18
    # Process the flaky-scoring job queued after the main-branch run was ingested.
    assert run_once(factory, lambda: variants)
    # Process the grouping job queued after the failed run was ingested.
    assert run_once(factory, lambda: variants)
    # Process the rules analysis job queued for the new group (AI is disabled here).
    assert run_once(factory, lambda: variants)
    # Process the clustering job queued because that grouping created a new group.
    assert run_once(factory, lambda: variants)
    enqueue(db, "sync_repo", {"repo_id": repo.id})
    assert run_once(factory, lambda: variants)
    assert not run_once(factory, lambda: variants)
    assert len(db.scalars(jobs).all()) == 2
    assert all(job.status == "done" for job in db.scalars(jobs))


def test_run_details_summary_and_filtered_results(client, db, repo, run, variants):
    url = f"/api/runs/{run.id}"
    assert client.get(url).json()["tests"] is None
    ingest_run_tests(db, variants, repo, run)
    detail = client.get(url).json()
    assert detail["tests"] == {"passed": 17, "failed": 1, "skipped": 0}
    assert [(row["variant"], row["total"]) for row in detail["variants"]] == sorted(
        (variant, 9) for variant in {row["variant"] for row in detail["variants"]}
    )
    results = client.get(f"{url}/tests").json()
    assert len(results) == 18
    assert results == sorted(
        results, key=lambda row: (row["classname"], row["name"], row["variant"])
    )
    response = client.get(f"{url}/tests?status=failed")
    assert response.status_code == 200
    (failure,) = response.json()
    assert failure["name"] == "test_inventory_sync_is_flaky"
    assert failure["variant"] == PY312
    assert failure["status"] == "failed"
    assert failure["failure_type"] == "Failed"
    assert client.get("/api/runs/999999/tests").status_code == 404


def test_worker_defers_rate_limited_ingestion(
    db, clean_db, run, fake_github, monkeypatch, app_clock
):
    monkeypatch.setattr(get_settings(), "RATE_LIMIT_FLOOR", 100)
    wait = timedelta(minutes=5)
    fake_github.rate_limit_remaining = 1
    fake_github.rate_limit_reset = int((app_clock.now + wait).timestamp())
    job = enqueue(db, "ingest_tests", {"run_id": run.id})
    started = db_time(db)
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    finished = db_time(db)
    db.refresh(job)
    db.refresh(run)
    assert job.status == "queued" and job.attempts == 0
    # Deferred by the 5-minute wait on the database clock.
    assert started + wait <= job.run_after <= finished + wait
    assert not fake_github.artifact_calls
    assert run.tests_checked_at is None
