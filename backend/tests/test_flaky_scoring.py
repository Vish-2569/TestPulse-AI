import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import models
from app.config import get_settings
from app.queue import enqueue
from app.services.flaky import score_repository, score_test
from app.worker import run_once

V11 = "test-results-py3.11"
V12 = "test-results-py3.12"
START = datetime(2026, 1, 1, tzinfo=UTC)


def sha(label: str) -> str:
    return hashlib.sha1(label.encode()).hexdigest()


class History:
    """Builds runs and results for a single test on a repository whose default branch is main."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = models.Repository(github_id=99, owner="example", name="shop")
        db.add(self.repo)
        db.flush()
        self.case = self.add_case("test_inventory_sync_is_flaky")
        self.runs = 0

    def add_case(self, name: str) -> models.TestCase:
        case = models.TestCase(repo_id=self.repo.id, classname="tests.test_flaky", name=name)
        self.db.add(case)
        self.db.flush()
        return case

    def run(self, commit: str, *statuses: str, branch: str = "main", case=None):
        """Add one run; statuses are listed per variant (py3.11, then py3.12)."""
        self.runs += 1
        run = models.WorkflowRun(
            repo_id=self.repo.id,
            github_run_id=self.runs,
            workflow_name="CI",
            head_sha=sha(commit),
            head_branch=branch,
            event="push",
            status="completed",
            created_at=START + timedelta(hours=self.runs),
        )
        self.db.add(run)
        self.db.flush()
        for variant, status in zip((V11, V12), statuses, strict=False):
            self.db.add(
                models.TestResult(
                    test_case_id=(case or self.case).id,
                    run_id=run.id,
                    variant=variant,
                    status=status,
                )
            )
        return run

    def score(self, case=None) -> models.FlakyScore:
        self.db.commit()
        score_repository(self.db, self.repo)
        return self.db.get(models.FlakyScore, (case or self.case).id)


@pytest.fixture
def history(clean_db):
    with Session(clean_db) as db:
        yield History(db)


def test_same_commit_variants(history):
    history.run("a", "passed", "failed")
    score = history.score()
    assert score.state == "flaky" and score.is_flaky
    assert score.flaky_commits == [sha("a")[:7]]
    assert score.same_commit_flaky_count == 1
    assert score.reasons[0] == f"Passed and failed on the same commit {sha('a')[:7]}"
    assert score.score == 0.3


def test_same_commit_rerun(history):
    history.run("a", "failed")
    history.run("a", "passed")
    score = history.score()
    assert score.state == "flaky"
    assert score.flaky_commits == [sha("a")[:7]]
    assert (score.runs_considered, score.flips, score.failures) == (2, 1, 1)


def test_trap_fix_on_new_commit_is_not_flaky(history):
    for _ in range(5):
        history.run("a", "failed")
    for _ in range(6):
        history.run("b", "passed")
    score = history.score()
    assert score.state == "stable" and not score.is_flaky
    assert score.flips == 1
    assert score.same_commit_flaky_count == 0
    assert score.score == 0
    assert score.reasons == ["Changed status 1 time over 11 runs, never on the same commit"]


def test_real_matrix_pattern(history):
    for _ in range(5):
        history.run("a", "passed", "failed")
    history.run("a", "failed", "failed")
    for _ in range(5):
        history.run("b", "passed", "passed")
    score = history.score()
    assert score.state == "flaky"
    assert score.flaky_commits == [sha("a")[:7]]
    assert (score.runs_considered, score.failures, score.flips) == (11, 6, 1)
    assert score.flip_rate == 0.1
    assert score.score == 0.38
    assert score.reasons == [
        f"Passed and failed on the same commit {sha('a')[:7]}",
        "Flip rate 0.10 over 11 runs (1 flip)",
    ]


def test_alternating_across_commits(history):
    for index in range(10):
        history.run(f"c{index}", "passed" if index % 2 == 0 else "failed")
    score = history.score()
    assert score.state == "flaky"
    assert score.same_commit_flaky_count == 0
    assert (score.flips, score.flip_rate, score.failures) == (9, 1.0, 5)
    assert score.reasons == ["Flip rate 1.00 over 10 runs (9 flips)"]
    assert score.score == 0.4


def test_failing_streak(history):
    for index in range(4):
        history.run(f"ok{index}", "passed", "passed")
    for index in range(3):
        history.run(f"bad{index}", "failed", "error")
    score = history.score()
    assert score.state == "failing" and not score.is_flaky
    assert score.reasons == ["Failed in each of the last 3 runs"]


def test_always_passing(history):
    for index in range(10):
        history.run(f"c{index}", "passed", "passed")
    score = history.score()
    assert (score.state, score.score, score.flips, score.flip_rate) == ("stable", 0, 0, 0)
    assert score.reasons == ["Consistent results over 10 runs on main"]


def test_too_few_runs(history):
    history.run("a", "passed")
    history.run("b", "failed")
    score = history.score()
    assert score.state == "insufficient_data"
    assert score.reasons == ["Only 2 runs on main so far"]


def test_other_branches_are_ignored(history):
    history.run("a", "passed", "failed", branch="scenario/x")
    score = history.score()
    assert score.state == "insufficient_data"
    assert (score.runs_considered, score.flaky_commits) == (0, [])
    assert score.reasons == ["No runs on main yet"]


def test_window_excludes_old_flakiness(history):
    history.run("old", "passed", "failed")
    for index in range(get_settings().FLAKY_WINDOW_RUNS):
        history.run(f"c{index}", "passed", "passed")
    score = history.score()
    assert score.state == "stable"
    assert score.runs_considered == 30
    assert score.flaky_commits == []


def test_skipped_results_are_ignored(history):
    for index in range(5):
        history.run(f"c{index}", "passed", "skipped")
    for index in range(3):
        history.run(f"s{index}", "skipped", "skipped")
    score = history.score()
    assert score.state == "stable"
    assert (score.runs_considered, score.failures, score.same_commit_flaky_count) == (5, 0, 0)


def test_rescoring_upserts_one_row_per_case(history):
    other = history.add_case("test_total")
    for index in range(3):
        history.run(f"c{index}", "passed", "failed")
        history.run(f"c{index}", "passed", case=other)
    history.score()
    summary = score_repository(history.db, history.repo)
    assert summary == {
        "tests_scored": 2,
        "flaky": 1,
        "failing": 0,
        "stable": 0,
        "insufficient_data": 1,
    }
    assert history.db.scalar(select(func.count()).select_from(models.FlakyScore)) == 2


def test_ingest_queues_one_score_job_for_default_branch(history, clean_db, fake_github):
    other = history.run("x", branch="scenario/x")
    first = history.run("a")
    second = history.run("b")
    for run in (other, first, second):
        enqueue(history.db, "ingest_tests", {"run_id": run.id})
    factory = sessionmaker(clean_db)
    scoring = select(models.IngestJob).filter_by(type="score_flaky")

    assert run_once(factory, lambda: fake_github)
    assert history.db.scalars(scoring).all() == []
    assert run_once(factory, lambda: fake_github)
    assert run_once(factory, lambda: fake_github)
    job = history.db.scalars(scoring).one()
    assert job.payload == {"repo_id": history.repo.id}
    assert job.status == "queued"

    assert run_once(factory, lambda: fake_github)
    history.db.refresh(job)
    assert job.status == "done"
    assert history.db.get(models.FlakyScore, history.case.id).state == "insufficient_data"


def test_scores_stay_within_bounds(history):
    for index in range(4):
        history.run(f"mixed{index}", "passed", "failed")
        history.run(f"pass{index}", "passed", "passed")
    history.score()
    scores = history.db.scalars(select(models.FlakyScore.score)).all()
    assert all(0 <= score <= 1 for score in scores)

    # Even runs mix results on one commit; odd runs pass, so every run flips.
    rows = [
        {"run_id": run, "run_created_at": run, "head_sha": f"s{run}", "status": status}
        for run in range(20)
        for status in (("passed", "failed") if run % 2 == 0 else ("passed",))
    ]
    extreme = score_test(rows, get_settings())
    assert extreme.score == 1.0
    assert extreme.reasons[3] == "Also mixed results on 7 other commits"
