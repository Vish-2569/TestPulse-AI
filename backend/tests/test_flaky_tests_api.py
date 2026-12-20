"""Flaky-test list, test detail evidence and history, checked against the real scorer."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.services.flaky import score_repository

V11, V12 = "py3.11", "py3.12"
START = datetime(2026, 1, 1, tzinfo=UTC)
P, F = "passed", "failed"


def add_run(db, repo, number, *, sha=None, branch="main", run_number=None):
    run = models.WorkflowRun(
        repo_id=repo.id,
        github_run_id=5000 + number,
        run_number=run_number,
        workflow_name="CI",
        head_sha=sha or f"{number:040x}",
        head_branch=branch,
        event="push",
        status="completed",
        conclusion="success",
        created_at=START + timedelta(days=number),
        started_at=START + timedelta(days=number, seconds=5),
    )
    db.add(run)
    db.flush()
    return run


def add_results(db, case, run, statuses, duration=40):
    for variant, status in zip((V11, V12), statuses, strict=True):
        db.add(
            models.TestResult(
                test_case_id=case.id,
                run_id=run.id,
                variant=variant,
                status=status,
                duration_ms=duration,
            )
        )


@pytest.fixture
def scenario(clean_db):
    with Session(clean_db, expire_on_commit=False) as db:
        repo = models.Repository(github_id=77, owner="acme", name="shop")
        db.add(repo)
        db.flush()
        rerun_sha = "219b7e9" + "0" * 33
        runs = {
            1: add_run(db, repo, 1, run_number=21),
            2: add_run(db, repo, 2, sha=rerun_sha, run_number=22),
            3: add_run(db, repo, 3, sha=rerun_sha, run_number=23),  # re-run of the same commit
            4: add_run(db, repo, 4, run_number=24),
            5: add_run(db, repo, 5, run_number=25),
            6: add_run(db, repo, 6, run_number=26),
        }
        feature = add_run(db, repo, 7, branch="feature/x", run_number=27)

        def case(name):
            test_case = models.TestCase(repo_id=repo.id, classname="tests.test_shop", name=name)
            db.add(test_case)
            db.flush()
            return test_case

        flaky, failing, stable, new = (
            case("test_flaky"),
            case("test_failing"),
            case("test_stable"),
            case("test_new"),
        )
        # Run-level outcomes for test_flaky: P F P F P F (5 flips); runs 2 and 3 share a commit.
        for number, statuses in {
            1: (P, P),
            2: (F, P),
            3: (P, P),
            4: (P, F),
            5: (P, P),
            6: (F, "error"),
        }.items():
            add_results(db, flaky, runs[number], statuses, duration=number * 10)
        for number in range(1, 7):
            add_results(db, failing, runs[number], (F, F) if number >= 4 else (P, P))
            add_results(db, stable, runs[number], (P, "skipped"))
        for number in (5, 6):
            add_results(db, new, runs[number], (P, P))
        # A failure on another branch never counts.
        add_results(db, stable, feature, (F, F))
        old_group = models.FailureGroup(
            repo_id=repo.id,
            fingerprint="a" * 16,
            kind="test",
            test_case_id=flaky.id,
            title="old",
            signature="old",
            status="resolved",
            last_seen_at=START,
        )
        open_group = models.FailureGroup(
            repo_id=repo.id,
            fingerprint="b" * 16,
            kind="test",
            test_case_id=flaky.id,
            title="Simulated timeout",
            signature="sig",
            status="open",
            last_seen_at=START - timedelta(days=9),
        )
        db.add_all([old_group, open_group])
        db.commit()
        score_repository(db, repo)
        yield {
            "repo": repo,
            "runs": runs,
            "feature": feature,
            "ids": {"flaky": flaky.id, "failing": failing.id, "stable": stable.id, "new": new.id},
            "open_group": open_group.id,
            "rerun_sha": rerun_sha,
        }


def flaky_list(client, scenario, **params):
    response = client.get(f"/api/repos/{scenario['repo'].id}/flaky-tests", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def names(page) -> list[str]:
    return [item["name"].split("::")[1] for item in page["items"]]


# ----------------------------------------------------------------------------- list


def test_default_list_is_flaky_tests_with_history_fields(client, scenario):
    page = flaky_list(client, scenario)
    assert names(page) == ["test_flaky"] and page["total"] == 1
    (item,) = page["items"]
    assert (item["runs"], item["failures"], item["flips"]) == (6, 3, 5)
    assert item["failure_rate"] == 0.5 and item["flip_rate"] == 1.0
    assert item["name"] == "tests.test_shop::test_flaky"
    # Newest failed or errored result on the default branch (run 6), not the feature branch.
    assert datetime.fromisoformat(item["last_failure_at"]) == scenario["runs"][6].created_at
    # The open group wins over the more recently seen resolved one.
    assert item["failure_group_id"] == scenario["open_group"]
    assert item["scored_at"] is not None


@pytest.mark.parametrize(
    "state,expected",
    [
        ("failing", ["test_failing"]),
        ("stable", ["test_stable"]),
        ("insufficient_data", ["test_new"]),
        ("all", ["test_flaky", "test_failing", "test_new", "test_stable"]),
    ],
)
def test_state_filter(client, scenario, state, expected):
    assert names(flaky_list(client, scenario, state=state)) == expected


def test_search_sort_and_pagination(client, scenario):
    assert names(flaky_list(client, scenario, state="all", q="FAIL")) == ["test_failing"]
    assert names(flaky_list(client, scenario, state="all", q="test_shop::test_st")) == [
        "test_stable"
    ]
    assert names(flaky_list(client, scenario, state="all", q="%")) == []
    # failure_rate: failing 3/6 = flaky 3/6, then by score; stable and new 0.
    assert names(flaky_list(client, scenario, state="all", sort="failure_rate"))[:2] == [
        "test_flaky",
        "test_failing",
    ]
    by_last_failure = flaky_list(client, scenario, state="all", sort="last_failure")
    # Both last failed in run 6: the tie is broken by name.
    assert names(by_last_failure)[:2] == ["test_failing", "test_flaky"]
    assert [item["last_failure_at"] is None for item in by_last_failure["items"]] == [
        False,
        False,
        True,
        True,
    ]
    second = flaky_list(client, scenario, state="all", page_size=3, page=2)
    assert (names(second), second["total"]) == (["test_stable"], 4)
    url = f"/api/repos/{scenario['repo'].id}/flaky-tests"
    for params in ({"sort": "name"}, {"page": 0}, {"page_size": 101}, {"state": "bogus"}):
        assert client.get(url, params=params).status_code == 422


# ----------------------------------------------------------------------------- detail and evidence


def detail(client, scenario, key, **params):
    response = client.get(f"/api/tests/{scenario['ids'][key]}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_evidence_matches_the_scorer(client, scenario):
    data = detail(client, scenario, "flaky", branch="main")
    evidence = data["evidence"]
    stored = data["flaky"]
    assert (
        (evidence["state"], evidence["score"])
        == (stored["state"], stored["score"])
        == ("flaky", stored["score"])
    )
    assert (evidence["runs"], evidence["failures"], evidence["flips"]) == (6, 3, 5)
    assert evidence["flip_rate"] == stored["flip_rate"] == 1.0
    assert evidence["reasons"] == stored["reasons"]
    # The re-run commit (runs 22 and 23) and run 24, where py3.11 passed and py3.12 failed:
    # the scorer compares results, so one commit with mixed variants counts too.
    rerun, mixed_variants = evidence["same_commit"]
    assert rerun["sha"] == scenario["rerun_sha"] and rerun["short_sha"] == "219b7e9"
    assert (rerun["passed"], rerun["failed"], rerun["run_numbers"]) == (3, 1, [22, 23])
    assert [run["failed"] for run in rerun["runs"]] == [True, False]
    # Each run lists its per-variant outcomes, sorted by variant.
    assert [run["results"] for run in rerun["runs"]] == [
        [{"variant": V11, "status": F}, {"variant": V12, "status": P}],
        [{"variant": V11, "status": P}, {"variant": V12, "status": P}],
    ]
    assert rerun["runs"][0]["html_url"] == "https://github.com/acme/shop/actions/runs/5002"
    assert (mixed_variants["passed"], mixed_variants["failed"], mixed_variants["run_numbers"]) == (
        1,
        1,
        [24],
    )
    assert stored["same_commit_flaky_count"] == 2
    assert stored["flaky_commits"] == [rerun["short_sha"], mixed_variants["short_sha"]]
    assert evidence["branch"] == "main"


def test_thresholds_and_window_come_from_settings(client, scenario, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "FLAKY_MIN_RUNS", 9)
    monkeypatch.setattr(settings, "FLAKY_WINDOW_RUNS", 3)
    monkeypatch.setattr(settings, "FAILING_STREAK", 2)
    evidence = detail(client, scenario, "failing")["evidence"]
    assert evidence["thresholds"] == {
        "min_runs": 9,
        "min_flips": settings.FLAKY_MIN_FLIPS,
        "min_flip_rate": settings.FLAKY_FLIP_THRESHOLD,
        "min_failures": settings.FLAKY_MIN_FAILURES,
        "window_runs": 3,
        "failing_streak": 2,
    }
    # Only the newest 3 default-branch runs are considered, like the scorer.
    assert (evidence["runs"], evidence["failures"], evidence["state"]) == (3, 3, "failing")
    new = detail(client, scenario, "new")["evidence"]
    assert (new["state"], new["runs"]) == ("insufficient_data", 2)


def test_detail_fields(client, scenario):
    data = detail(client, scenario, "flaky", branch="main")
    assert data["full_name"] == "tests.test_shop::test_flaky" and data["name"] == "test_flaky"
    assert data["repo"] == {
        "id": scenario["repo"].id,
        "owner": "acme",
        "name": "shop",
        "default_branch": "main",
    }
    assert data["failure_group_id"] == scenario["open_group"]
    # 12 results on main from 6 runs (two variants each): 8 passed, 3 failed, 1 error.
    assert (data["total"], data["run_count"]) == (12, 6)
    assert (data["passed"], data["failed"], data["error"]) == (8, 3, 1)
    # All branches: the feature-branch run adds one run (and two results) for test_stable.
    everywhere = detail(client, scenario, "stable")
    assert (everywhere["total"], everywhere["run_count"]) == (14, 7)
    # percentile_cont interpolates: 10,10,20,...,60,60 gives a median of 35 and a p90 of 59.
    assert data["median_duration_ms"] == 35 and data["p90_duration_ms"] == 59
    stable = detail(client, scenario, "stable")
    assert stable["evidence"]["state"] == "stable" and stable["evidence"]["same_commit"] == []
    assert stable["failure_group_id"] is None


# ----------------------------------------------------------------------------- history


def test_history_is_newest_first_per_variant_on_the_default_branch(client, scenario):
    url = f"/api/tests/{scenario['ids']['flaky']}/history"
    rows = client.get(url).json()
    assert [(row["run_number"], row["variant"], row["status"]) for row in rows[:4]] == [
        (26, V11, "failed"),
        (26, V12, "error"),
        (25, V11, "passed"),
        (25, V12, "passed"),
    ]
    assert len(rows) == 12 and {row["head_branch"] for row in rows} == {"main"}
    newest = rows[0]
    assert newest["html_url"] == "https://github.com/acme/shop/actions/runs/5006"
    assert newest["short_sha"] == f"{6:040x}"[:7] and newest["duration_ms"] == 60
    assert datetime.fromisoformat(newest["started_at"]) == scenario["runs"][6].started_at
    assert len(client.get(url, params={"limit": 3}).json()) == 3
    feature = client.get(
        f"/api/tests/{scenario['ids']['stable']}/history", params={"branch": "feature/x"}
    ).json()
    assert [(row["run_number"], row["status"]) for row in feature] == [
        (27, "failed"),
        (27, "failed"),
    ]


def test_unknown_ids_are_404(client, clean_db):
    assert client.get("/api/tests/999999").status_code == 404
    assert client.get("/api/tests/999999/history").status_code == 404
    assert client.get("/api/repos/999999/flaky-tests").status_code == 404
