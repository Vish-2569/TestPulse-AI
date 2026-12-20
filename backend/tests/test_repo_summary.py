"""GET /api/repos/{id}/summary on a seeded scenario. Times are relative to the database clock."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models
from app.ai.prompt import PROMPT_VERSION
from app.ai.rules import RULES_MODEL, RULES_VERSION
from app.config import get_settings
from tests.db_clock import db_time

MODEL = "summary-model"


class Seed:
    def __init__(self, db: Session, github_id: int, default_branch: str = "main") -> None:
        self.db = db
        self.now = db_time(db)
        self.repo = models.Repository(
            github_id=github_id,
            owner="acme",
            name=f"shop{github_id}",
            default_branch=default_branch,
        )
        db.add(self.repo)
        db.flush()
        self.counter = 0

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    def run(
        self,
        hours_ago,
        conclusion="success",
        *,
        status="completed",
        branch="main",
        duration=60,
        attempt=1,
    ):
        number = self._next()
        run = models.WorkflowRun(
            repo_id=self.repo.id,
            github_run_id=self.repo.github_id * 1000 + number,
            run_attempt=attempt,
            workflow_name="CI",
            head_sha=f"{number:040x}",
            head_branch=branch,
            event="push",
            status=status,
            conclusion=conclusion,
            created_at=self.now - timedelta(hours=hours_ago),
            started_at=self.now - timedelta(hours=hours_ago),
            duration_s=duration,
        )
        self.db.add(run)
        self.db.flush()
        return run

    def group(self, title, runs, *, status="open", first_seen=None):
        group = models.FailureGroup(
            repo_id=self.repo.id,
            fingerprint=f"{self.repo.github_id:04x}{self._next():012x}",
            kind="test",
            title=title,
            signature=title,
            status=status,
            occurrence_count=len(runs),
            first_seen_at=first_seen or min(run.created_at for run in runs),
            last_seen_at=max(run.created_at for run in runs),
        )
        self.db.add(group)
        self.db.flush()
        for run in runs:
            self.db.add(
                models.Failure(
                    group_id=group.id,
                    run_id=run.id,
                    source="junit",
                    source_key=f"k{self._next()}",
                    excerpt=title,
                )
            )
        self.db.flush()
        return group

    def analysis(self, group, source, category, status="verified"):
        rules = source == "rules"
        self.db.add(
            models.AIAnalysis(
                failure_group_id=group.id,
                source=source,
                rule_id="seeded" if rules else None,
                model=RULES_MODEL if rules else MODEL,
                prompt_version=RULES_VERSION if rules else PROMPT_VERSION,
                status=status,
                category=category,
                attempts=0,
                prompt_hash="0" * 64,
                latency_ms=0,
                excerpt_source="junit",
            )
        )

    def flaky(self, name, state, score, runs=20, failures=4):
        case = models.TestCase(repo_id=self.repo.id, classname="tests.test_shop", name=name)
        self.db.add(case)
        self.db.flush()
        self.db.add(
            models.FlakyScore(
                test_case_id=case.id,
                state=state,
                is_flaky=state == "flaky",
                score=score,
                runs_considered=runs,
                failures=failures,
            )
        )
        return case


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(get_settings(), "GEMINI_MODEL", MODEL)


@pytest.fixture
def scenario(clean_db, model):
    with Session(clean_db, expire_on_commit=False) as db:
        seed = Seed(db, github_id=41)
        main_runs = {
            "r1": seed.run(24, "success", duration=100),
            "r2": seed.run(48, "success", duration=200, attempt=2),
            "r3": seed.run(49, "failure", duration=300),
            "cancelled": seed.run(25, "cancelled", duration=50),
            "running": seed.run(1, None, status="in_progress", duration=None),
            "old": seed.run(240, "failure", duration=999),
        }
        feature = seed.run(23, "failure", branch="feature/x", duration=1000)
        runs = {**main_runs, "feature": feature}
        g1 = seed.group("Timeout A", [runs["r3"], feature])
        g2 = seed.group("Missing module", [runs["old"], runs["r3"]])
        g3 = seed.group("Resolved bug", [runs["r3"]], status="resolved")
        g4 = seed.group("Old only", [runs["old"]])
        seed.analysis(g1, "rules", "timeout")
        seed.analysis(g1, "ai", "timeout")
        seed.analysis(g2, "rules", "dependency")
        seed.analysis(g3, "rules", "timeout")
        seed.analysis(g3, "ai", "test_assertion")
        t1 = seed.flaky("test_sync", "flaky", 0.6, runs=20, failures=5)
        t2 = seed.flaky("test_upload", "flaky", 0.3)
        seed.flaky("test_broken", "failing", 0.9)
        seed.flaky("test_ok", "stable", 0.0)
        db.add_all(
            [
                models.IngestJob(
                    type="sync_repo",
                    payload={"repo_id": seed.repo.id},
                    status="done",
                    finished_at=seed.now - timedelta(hours=2),
                ),
                models.IngestJob(
                    type="sync_repo", payload={"repo_id": seed.repo.id}, status="queued"
                ),
            ]
        )
        # Another repository's data must never leak into this summary.
        other = Seed(db, github_id=42)
        other_run = other.run(2, "failure")
        other.group("Other repo", [other_run])
        other.flaky("test_other", "flaky", 0.99)
        db.add(
            models.IngestJob(
                type="sync_repo",
                payload={"repo_id": other.repo.id},
                status="done",
                finished_at=seed.now,
            )
        )
        db.commit()
        yield {"seed": seed, "runs": runs, "groups": (g1, g2, g3, g4), "flaky": (t1, t2)}


def get_summary(client, repo_id, **params):
    response = client.get(f"/api/repos/{repo_id}/summary", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def utc_day(value) -> str:
    return value.astimezone(UTC).date().isoformat()


def test_kpis_on_seeded_scenario(client, scenario):
    seed = scenario["seed"]
    data = get_summary(client, seed.repo.id, days=7)
    assert (data["days"], data["default_branch"]) == (7, "main")
    # Main branch, in window: r1, r2 succeeded; r3 failed. Cancelled, in-progress, the
    # 10-day-old run and the feature-branch run are excluded.
    assert (data["runs_succeeded"], data["runs_failed"]) == (2, 1)
    assert data["run_success_rate"] == pytest.approx(2 / 3)
    # Completed main-branch runs in the window: 100, 200, 300 and the cancelled 50.
    assert data["median_run_duration_seconds"] == 150
    # g1, g2 and g4 are open (g3 is resolved); only g1 was first seen in the window.
    assert (data["open_failure_groups"], data["new_failure_groups"]) == (3, 1)
    assert (data["flaky_tests"], data["failing_tests"]) == (2, 1)
    # AI answers on g1 (agrees with rules) and g3 (disagrees).
    assert data["ai"] == {"groups_with_analysis": 2, "groups_compared": 2, "agreement_rate": 0.5}
    # The latest finished sync of this repository; queued syncs and other repos are ignored.
    assert datetime.fromisoformat(data["last_synced_at"]) == seed.now - timedelta(hours=2)


def test_trend_counts_each_day_of_the_window(client, scenario):
    seed, runs = scenario["seed"], scenario["runs"]
    data = get_summary(client, seed.repo.id, days=7)
    trend = data["trend"]
    today = seed.now.astimezone(UTC).date()
    assert [day["date"] for day in trend] == [
        (today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)
    ]
    expected = {day["date"]: [0, 0] for day in trend}
    for name, outcome in (("r1", 0), ("r2", 0), ("r3", 1)):
        expected[utc_day(runs[name].created_at)][outcome] += 1
    assert {day["date"]: [day["passed"], day["failed"]] for day in trend} == expected
    assert date.fromisoformat(data["window_start"][:10]) == today - timedelta(days=6)


def test_lists(client, scenario):
    seed, runs = scenario["seed"], scenario["runs"]
    g1, g2, _, _ = scenario["groups"]
    t1, t2 = scenario["flaky"]
    data = get_summary(client, seed.repo.id, days=7)

    # Open groups with occurrences in the window (any branch); resolved and old-only excluded.
    top = data["top_failure_groups"]
    assert [(group["id"], group["occurrences"]) for group in top] == [(g1.id, 2), (g2.id, 1)]
    assert (top[0]["category"], top[0]["category_source"], top[0]["agreement"]) == (
        "timeout",
        "ai",
        True,
    )
    assert (top[1]["category"], top[1]["category_source"], top[1]["agreement"]) == (
        "dependency",
        "rules",
        None,
    )
    assert top[0]["title"] == "Timeout A" and top[0]["kind"] == "test"

    flaky = data["top_flaky_tests"]
    assert [test["test_case_id"] for test in flaky] == [t1.id, t2.id]
    assert flaky[0] == {
        "test_case_id": t1.id,
        "name": "tests.test_shop::test_sync",
        "score": 0.6,
        "state": "flaky",
        "runs": 20,
        "failures": 5,
    }

    latest = data["latest_runs"]
    order = ["running", "feature", "r1", "cancelled", "r2"]
    assert [run["id"] for run in latest] == [runs[name].id for name in order]
    assert latest[1]["branch"] == "feature/x" and latest[0]["conclusion"] is None
    r2 = latest[4]
    assert r2["html_url"] == (
        f"https://github.com/acme/shop41/actions/runs/{runs['r2'].github_run_id}/attempts/2"
    )
    assert latest[2]["html_url"].endswith(f"/actions/runs/{runs['r1'].github_run_id}")
    assert r2["duration_seconds"] == 200


def test_longer_window_includes_older_runs(client, scenario):
    seed = scenario["seed"]
    data = get_summary(client, seed.repo.id, days=14)
    assert len(data["trend"]) == 14
    assert (data["runs_succeeded"], data["runs_failed"]) == (2, 2)  # the 10-day-old failure
    assert data["new_failure_groups"] == 3  # g2 and g4 were first seen 10 days ago


@pytest.mark.parametrize("days", [7, 14, 30])
def test_trend_has_one_entry_per_day(client, clean_db, days):
    with Session(clean_db) as db:
        repo_id = Seed(db, github_id=43).repo.id
        db.commit()
    assert len(get_summary(client, repo_id, days=days)["trend"]) == days


def test_default_window_is_14_days(client, clean_db):
    with Session(clean_db) as db:
        repo_id = Seed(db, github_id=44).repo.id
        db.commit()
    data = get_summary(client, repo_id)
    assert data["days"] == 14 and len(data["trend"]) == 14


@pytest.mark.parametrize("days", ["10", "0", "abc", "-7"])
def test_invalid_window_is_rejected(client, clean_db, days):
    with Session(clean_db) as db:
        repo_id = Seed(db, github_id=45).repo.id
        db.commit()
    assert client.get(f"/api/repos/{repo_id}/summary", params={"days": days}).status_code == 422


def test_unknown_repo_is_404(client, clean_db):
    response = client.get("/api/repos/999999/summary")
    assert response.status_code == 404 and response.json() == {"detail": "Repository not connected"}


def test_empty_repo_returns_zeros_and_nulls(client, clean_db, model):
    with Session(clean_db) as db:
        repo_id = Seed(db, github_id=46).repo.id
        db.commit()
    data = get_summary(client, repo_id, days=7)
    assert data["run_success_rate"] is None and data["median_run_duration_seconds"] is None
    assert (data["runs_succeeded"], data["runs_failed"]) == (0, 0)
    assert (data["open_failure_groups"], data["new_failure_groups"]) == (0, 0)
    assert (data["flaky_tests"], data["failing_tests"]) == (0, 0)
    assert data["ai"] == {"groups_with_analysis": 0, "groups_compared": 0, "agreement_rate": None}
    assert data["last_synced_at"] is None
    assert data["trend"] == [{**day, "passed": 0, "failed": 0} for day in data["trend"]]
    assert data["top_failure_groups"] == data["top_flaky_tests"] == data["latest_runs"] == []


def count_statements(client, clean_db, repo_id) -> int:
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(clean_db, "before_cursor_execute", record)
    try:
        get_summary(client, repo_id, days=30)
    finally:
        event.remove(clean_db, "before_cursor_execute", record)
    return len(statements)


def test_query_count_is_fixed(client, clean_db, model):
    with Session(clean_db) as db:
        small = Seed(db, github_id=47)
        small.group("one", [small.run(2, "failure")])
        large = Seed(db, github_id=48)
        for index in range(25):
            run = large.run(index + 1, "failure" if index % 2 else "success")
            group = large.group(f"error {index}", [run])
            large.analysis(group, "rules", "timeout")
            large.analysis(group, "ai", "timeout")
            large.flaky(f"test_{index}", "flaky", index / 100)
        db.commit()
        small_id, large_id = small.repo.id, large.repo.id
    small_count = count_statements(client, clean_db, small_id)
    large_count = count_statements(client, clean_db, large_id)
    assert small_count == large_count <= 10
