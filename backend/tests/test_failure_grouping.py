import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import models
from app.github_client import LogExpired
from app.junit_parser import parse_junit
from app.queue import enqueue
from app.services import failure_grouping
from app.services.failure_grouping import (
    choose_title,
    fingerprint,
    process_run_failures,
    refresh_group_titles,
)
from app.worker import run_once

FIXTURES = Path(__file__).parent / "fixtures"
LOG_INDEX = json.loads((FIXTURES / "logs" / "index.json").read_text(encoding="utf-8"))
PY311 = "test-results-py3.11"
PY312 = "test-results-py3.12"
START = datetime(2026, 1, 1, tzinfo=UTC)
CI_ADDRESS = "0x7e5a36d1ac90"
LAPTOP_ADDRESS = "0x000001A4B47CAD80"


def junit_message(filename: str, test_name: str) -> str:
    cases = parse_junit((FIXTURES / "junit" / filename).read_bytes())
    return next(case.failure_message for case in cases if case.name == test_name)


ASSERTION = junit_message("assertion_bug.xml", "test_discount_can_be_changed_or_cleared")
FLAKY = junit_message("main_flaky_failed.xml", "test_inventory_sync_is_flaky")
TIMEOUT = junit_message("timeout.xml", "test_inventory_api_responds")
FLAKY_LOG = (FIXTURES / "logs" / "flaky_main.log").read_text(encoding="utf-8")
PYTEST_STEP = LOG_INDEX["flaky_main.log"]["failed_step"]


class Scenario:
    """Builds one repository with runs, test results and jobs directly in the database."""

    def __init__(self, db: Session, gh) -> None:
        self.db = db
        self.gh = gh
        self.repo = models.Repository(github_id=4321, owner="example", name="shop")
        db.add(self.repo)
        db.flush()
        self.runs = 0
        self.jobs = 0
        self.cases: dict[tuple[str, str], models.TestCase] = {}

    def run(self, conclusion: str = "failure") -> models.WorkflowRun:
        self.runs += 1
        run = models.WorkflowRun(
            repo_id=self.repo.id,
            # Clear of the fake GitHub client's own run ids, which a sync would upsert.
            github_run_id=5000 + self.runs,
            workflow_name="CI",
            head_sha=f"{self.runs:040x}",
            head_branch="main",
            event="push",
            status="completed",
            conclusion=conclusion,
            created_at=START + timedelta(hours=self.runs),
        )
        self.db.add(run)
        self.db.flush()
        return run

    def result(self, run, name, status, message="", variant=PY312, classname="tests.test_cart"):
        case = self.cases.get((classname, name))
        if case is None:
            case = models.TestCase(repo_id=self.repo.id, classname=classname, name=name)
            self.db.add(case)
            self.db.flush()
            self.cases[(classname, name)] = case
        result = models.TestResult(
            test_case_id=case.id,
            run_id=run.id,
            variant=variant,
            status=status,
            failure_message=message or None,
        )
        self.db.add(result)
        self.db.flush()
        return result

    def job(self, run, name, log, conclusion="failure", failed_step=PYTEST_STEP):
        self.jobs += 1
        job = models.Job(
            run_id=run.id,
            github_job_id=9000 + self.jobs,
            name=name,
            status="completed",
            conclusion=conclusion,
            failed_step=failed_step,
        )
        self.db.add(job)
        self.db.flush()
        self.gh.logs[job.github_job_id] = log
        return job

    def process(self, run) -> dict:
        self.db.commit()
        return process_run_failures(self.db, self.gh, self.repo, run)

    def groups(self) -> list[models.FailureGroup]:
        return self.db.scalars(select(models.FailureGroup).order_by(models.FailureGroup.id)).all()

    def failures(self) -> list[models.Failure]:
        return self.db.scalars(select(models.Failure).order_by(models.Failure.id)).all()


@pytest.fixture
def scenario(clean_db, fake_github):
    with Session(clean_db) as db:
        yield Scenario(db, fake_github)


def test_same_assertion_with_different_addresses_is_one_group(scenario):
    first, second = scenario.run(), scenario.run()
    test = "test_discount_can_be_changed_or_cleared"
    scenario.result(first, test, "failed", ASSERTION)
    scenario.result(second, test, "failed", ASSERTION.replace(CI_ADDRESS, LAPTOP_ADDRESS))
    assert scenario.process(first)["groups_created"] == 1
    summary = scenario.process(second)
    assert (summary["groups_created"], summary["groups_updated"]) == (0, 1)
    (group,) = scenario.groups()
    assert group.occurrence_count == 2
    assert group.kind == "test"
    assert "<ADDR>" in group.signature


def test_flaky_failure_across_runs_and_variants_is_one_group(scenario):
    first, second = scenario.run(), scenario.run()
    test = "test_inventory_sync_is_flaky"
    scenario.result(first, test, "failed", FLAKY, variant=PY311, classname="tests.test_flaky")
    scenario.result(first, test, "failed", FLAKY, variant=PY312, classname="tests.test_flaky")
    scenario.result(second, test, "passed", variant=PY311, classname="tests.test_flaky")
    scenario.result(second, test, "failed", FLAKY, variant=PY312, classname="tests.test_flaky")
    assert scenario.process(first)["test_failures"] == 2
    assert scenario.process(second)["test_failures"] == 1
    (group,) = scenario.groups()
    assert group.occurrence_count == 3
    assert sorted(f.variant for f in scenario.failures()) == [PY311, PY312, PY312]


def test_different_tests_with_the_same_message_are_separate(scenario):
    run = scenario.run()
    scenario.result(run, "test_alpha", "failed", FLAKY)
    scenario.result(run, "test_beta", "failed", FLAKY)
    assert scenario.process(run)["groups_created"] == 2
    groups = scenario.groups()
    assert len(groups) == 2
    assert groups[0].signature == groups[1].signature
    assert groups[0].fingerprint != groups[1].fingerprint


def test_same_test_with_different_failures_is_separate(scenario):
    first, second = scenario.run(), scenario.run()
    scenario.result(first, "test_inventory", "failed", ASSERTION)
    scenario.result(second, "test_inventory", "failed", TIMEOUT)
    scenario.process(first)
    scenario.process(second)
    groups = scenario.groups()
    assert len(groups) == 2
    assert {group.test_case_id for group in groups} == {
        scenario.cases[("tests.test_cart", "test_inventory")].id
    }


def test_reprocessing_a_run_adds_nothing(scenario):
    run = scenario.run()
    scenario.result(run, "test_inventory_sync_is_flaky", "failed", FLAKY, variant=PY311)
    scenario.result(run, "test_inventory_sync_is_flaky", "error", FLAKY, variant=PY312)
    first = scenario.process(run)
    second = scenario.process(run)
    assert first["test_failures"] == 2
    assert second == {
        "test_failures": 0,
        "job_failures": 0,
        "groups_created": 0,
        "groups_updated": 0,
        "logs_downloaded": 0,
    }
    assert len(scenario.failures()) == 2
    assert scenario.groups()[0].occurrence_count == 2


def test_job_logs_group_matrix_jobs_when_no_tests_failed(scenario):
    run = scenario.run()
    scenario.result(run, "test_inventory_sync_is_flaky", "passed")
    scenario.job(run, "tests (3.11)", FLAKY_LOG)
    scenario.job(run, "tests (3.12)", FLAKY_LOG)
    scenario.job(run, "lint", "ok", conclusion="success")
    summary = scenario.process(run)
    assert (summary["logs_downloaded"], summary["job_failures"]) == (2, 2)
    assert scenario.gh.log_downloads == [9001, 9002]
    (group,) = scenario.groups()
    assert (group.kind, group.occurrence_count, group.test_case_id) == ("job", 2, None)
    failure = scenario.failures()[0]
    assert failure.source == "log"
    assert "Simulated inventory sync timeout" in failure.excerpt
    assert " | " in failure.excerpt  # rendered with line numbers
    assert sorted(f.variant for f in scenario.failures()) == ["tests (3.11)", "tests (3.12)"]


def test_no_logs_when_tests_explain_the_failure(scenario):
    run = scenario.run()
    scenario.result(run, "test_inventory_sync_is_flaky", "failed", FLAKY)
    scenario.job(run, "tests (3.12)", FLAKY_LOG)
    summary = scenario.process(run)
    assert scenario.gh.log_downloads == []
    assert (summary["test_failures"], summary["job_failures"]) == (1, 0)


def test_tokens_are_redacted_before_storage(scenario):
    token = "ghp" + "_" + "A" * 36
    log = "\n".join(
        [
            f"##[group]{PYTEST_STEP}",
            "##[endgroup]",
            f"E   RuntimeError: login failed for {token}",
            "##[error]Process completed with exit code 1.",
        ]
    )
    run = scenario.run()
    scenario.job(run, "tests (3.12)", log)
    scenario.process(run)
    (failure,) = scenario.failures()
    (group,) = scenario.groups()
    assert "[REDACTED:github_token]" in failure.excerpt
    assert token not in failure.excerpt
    assert token not in group.signature
    assert "[REDACTED:github_token]" in group.signature


def test_expired_log_is_skipped(scenario, caplog, monkeypatch):
    # The migration fixture's logging config disables loggers that already exist.
    monkeypatch.setattr(failure_grouping.logger, "disabled", False)
    run = scenario.run()
    scenario.job(run, "tests (3.12)", LogExpired("gone"))
    summary = scenario.process(run)
    assert summary["logs_downloaded"] == 0
    assert scenario.groups() == []
    scenario.db.refresh(run)
    assert run.failures_processed_at is not None
    assert "gone" in caplog.text


def test_first_and_last_seen_follow_run_times(scenario):
    runs = [scenario.run() for _ in range(3)]
    for run in runs:
        scenario.result(run, "test_inventory_sync_is_flaky", "failed", FLAKY)
    for run in (runs[2], runs[0], runs[1]):
        scenario.process(run)
    (group,) = scenario.groups()
    assert group.occurrence_count == 3
    assert group.first_seen_at == runs[0].created_at
    assert group.last_seen_at == runs[2].created_at
    assert group.last_run_id == runs[2].id


def test_real_collection_error_becomes_a_test_group(scenario):
    (case,) = parse_junit((FIXTURES / "junit" / "missing_dependency.xml").read_bytes())
    run = scenario.run()
    scenario.result(run, case.name, case.status, case.failure_message, classname=case.classname)
    scenario.process(run)
    (group,) = scenario.groups()
    stored_case = scenario.db.get(models.TestCase, group.test_case_id)
    assert (group.kind, stored_case.classname, stored_case.name) == ("test", "", "tests.test_money")
    assert "ModuleNotFoundError: No module named 'babel'" in group.signature
    assert group.fingerprint == fingerprint("test", "::tests.test_money", group.signature)


def test_title_is_the_first_signature_line(scenario):
    run = scenario.run()
    scenario.result(run, "test_short", "failed", FLAKY)
    scenario.result(run, "test_long", "failed", "E   ValueError: " + "x" * 500)
    scenario.process(run)
    for group in scenario.groups():
        first_line = group.signature.splitlines()[0]
        assert group.title == first_line[:200]
        assert len(group.title) <= 200
    assert {len(group.title) for group in scenario.groups()} == {
        len("Failed: Simulated inventory sync timeout"),
        200,
    }


def test_title_skips_location_lines_for_real_collection_error(scenario):
    (case,) = parse_junit((FIXTURES / "junit" / "missing_dependency.xml").read_bytes())
    run = scenario.run()
    scenario.result(run, case.name, case.status, case.failure_message, classname=case.classname)
    scenario.process(run)
    (group,) = scenario.groups()
    assert group.signature.splitlines()[0] == "tests/test_money.py:<N>: in <module>"
    assert group.title.startswith("ModuleNotFoundError")
    assert group.title == "ModuleNotFoundError: No module named 'babel'"


def test_title_falls_back_to_first_line_when_all_are_locations():
    signature = 'tests/test_money.py:<N>: in <module>\nFile "app/two.py", line <N>, in f'
    assert choose_title(signature) == "tests/test_money.py:<N>: in <module>"
    assert choose_title("") == ""


@pytest.mark.parametrize(
    "signature",
    [
        "tests/test_x.py:<N>: in <module>\nValueError: " + "x" * 500,
        "tests/" + "a" * 300 + ".py:<N>: Failed",
    ],
)
def test_titles_stay_within_200_characters(signature):
    assert len(choose_title(signature)) == 200


def test_existing_titles_are_corrected(scenario):
    (case,) = parse_junit((FIXTURES / "junit" / "missing_dependency.xml").read_bytes())
    first, second = scenario.run(), scenario.run()
    for run in (first, second):
        scenario.result(run, case.name, case.status, case.failure_message, classname=case.classname)
    scenario.process(first)
    (group,) = scenario.groups()

    # Simulate a group stored before choose_title existed.
    group.title = "tests/test_money.py:<N>: in <module>"
    scenario.db.commit()
    scenario.process(second)
    scenario.db.refresh(group)
    assert group.title == "ModuleNotFoundError: No module named 'babel'"

    group.title = "stale title"
    scenario.db.commit()
    assert refresh_group_titles(scenario.db, scenario.repo.id) == 1
    assert refresh_group_titles(scenario.db, scenario.repo.id) == 0
    scenario.db.refresh(group)
    assert group.title == "ModuleNotFoundError: No module named 'babel'"


def test_worker_queues_grouping_only_for_failed_runs(scenario, clean_db, fake_github):
    passed = scenario.run(conclusion="success")
    failed = scenario.run(conclusion="failure")
    scenario.db.commit()
    factory = sessionmaker(clean_db)
    grouping = select(models.IngestJob).filter_by(type="group_failures")

    def drain():
        while run_once(factory, lambda: fake_github):
            pass

    enqueue(scenario.db, "ingest_tests", {"run_id": passed.id})
    drain()
    assert scenario.db.scalars(grouping).all() == []

    enqueue(scenario.db, "ingest_tests", {"run_id": failed.id})
    drain()
    (job,) = scenario.db.scalars(grouping).all()
    assert job.payload == {"run_id": failed.id}
    assert job.status == "done"
    scenario.db.refresh(failed)
    assert failed.failures_processed_at is not None


def test_sync_backfills_grouping_for_checked_failed_runs(scenario, clean_db, fake_github):
    old = scenario.run(conclusion="failure")
    old.tests_checked_at = START
    scenario.db.commit()
    enqueue(scenario.db, "sync_repo", {"repo_id": scenario.repo.id})
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    jobs = scenario.db.scalars(select(models.IngestJob).filter_by(type="group_failures")).all()
    assert [job.payload for job in jobs] == [{"run_id": old.id}]
    assert scenario.db.scalar(select(func.count()).select_from(models.Failure)) == 0
