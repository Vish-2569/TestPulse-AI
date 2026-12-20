from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app import models
from app.worker import run_once


def when(day):
    return datetime(2026, 1, day, tzinfo=UTC)


def add_repo(db, github_id, name):
    repo = models.Repository(github_id=github_id, owner="example", name=name)
    db.add(repo)
    db.flush()
    return repo


def add_case(db, repo, name, state=None, score=0.0, failures=0, runs=10, day=1):
    case = models.TestCase(repo_id=repo.id, classname="tests.test_shop", name=name)
    db.add(case)
    db.flush()
    if state is not None:
        db.add(
            models.FlakyScore(
                test_case_id=case.id,
                state=state,
                is_flaky=state == "flaky",
                score=score,
                runs_considered=runs,
                failures=failures,
                flips=failures,
                flip_rate=0.25 if runs > 1 else None,
                same_commit_flaky_count=1 if state == "flaky" else 0,
                flaky_commits=["219b7e9"] if state == "flaky" else [],
                reasons=[f"Reason for {name}"],
                computed_at=when(day),
            )
        )
    return case


@pytest.fixture
def seeded(clean_db):
    with Session(clean_db) as db:
        repo = add_repo(db, 1, "shop")
        cases = {
            "high": add_case(db, repo, "test_flaky_high", "flaky", 0.9, 3),
            "more": add_case(db, repo, "test_flaky_more_failures", "flaky", 0.5, 4),
            "fewer": add_case(db, repo, "test_flaky_fewer_failures", "flaky", 0.5, 2),
            "failing": add_case(db, repo, "test_failing", "failing", 0.2, 3, runs=6, day=5),
            "stable": add_case(db, repo, "test_stable", "stable", 0.0, 0),
            "new": add_case(db, repo, "test_new", "insufficient_data", 0.0, 0, runs=2),
            "absent": add_case(db, repo, "test_absent", "insufficient_data", 0.0, 0, runs=0),
            "unscored": add_case(db, repo, "test_unscored"),
        }
        # A newer score in another repository must not leak into this one.
        other = add_repo(db, 2, "other")
        add_case(db, other, "test_other_flaky", "flaky", 1.0, 9, day=9)
        db.commit()
        return SimpleNamespace(
            repo_id=repo.id,
            other_id=other.id,
            ids={key: case.id for key, case in cases.items()},
            names={key: case.name for key, case in cases.items()},
        )


def listed(client, seeded, **params):
    response = client.get(f"/api/repos/{seeded.repo_id}/flaky-tests", params=params)
    assert response.status_code == 200
    return [row["test_id"] for row in response.json()["items"]]


def ids(seeded, *keys):
    return [seeded.ids[key] for key in keys]


def test_default_lists_flaky_by_score_then_failures(client, seeded):
    response = client.get(f"/api/repos/{seeded.repo_id}/flaky-tests")
    page = response.json()
    assert (page["total"], page["page"], page["page_size"]) == (3, 1, 20)
    rows = page["items"]
    assert [row["test_id"] for row in rows] == ids(seeded, "high", "more", "fewer")
    first = rows[0]
    assert first == {
        "test_id": seeded.ids["high"],
        "name": "tests.test_shop::test_flaky_high",
        "classname": "tests.test_shop",
        "file": None,
        "state": "flaky",
        "score": 0.9,
        "runs": 10,
        "failures": 3,
        "failure_rate": 0.3,
        "flips": 3,
        "flip_rate": 0.25,
        "last_failure_at": None,
        "failure_group_id": None,
        "scored_at": first["scored_at"],
    }
    assert datetime.fromisoformat(first["scored_at"]) == when(1)
    assert listed(client, seeded, page_size=1, page=2) == ids(seeded, "more")


def test_state_filters(client, seeded):
    assert listed(client, seeded, state="failing") == ids(seeded, "failing")
    assert listed(client, seeded, state="stable") == ids(seeded, "stable")
    assert listed(client, seeded, state="all") == ids(
        seeded, "high", "more", "fewer", "failing", "new", "stable"
    )
    response = client.get(f"/api/repos/{seeded.repo_id}/flaky-tests", params={"state": "bogus"})
    assert response.status_code == 422


def test_absent_tests_hidden_by_default(client, seeded):
    assert listed(client, seeded, state="insufficient_data") == ids(seeded, "new")
    assert listed(client, seeded, state="insufficient_data", include_absent=True) == ids(
        seeded, "absent", "new"
    )
    assert listed(client, seeded, state="all", include_absent="true") == ids(
        seeded, "high", "more", "fewer", "failing", "absent", "new", "stable"
    )


def test_summary_counts(client, seeded):
    response = client.get(f"/api/repos/{seeded.repo_id}/flaky/summary")
    assert response.status_code == 200
    body = response.json()
    assert datetime.fromisoformat(body.pop("computed_at")) == when(5)
    assert body == {
        "flaky": 3,
        "failing": 1,
        "stable": 1,
        "insufficient_data": 1,
        "absent_from_default_branch": 1,
        "default_branch": "main",
    }


def test_no_scores_yet(client, clean_db):
    with Session(clean_db) as db:
        repo = add_repo(db, 3, "empty")
        add_case(db, repo, "test_unscored")
        db.commit()
        repo_id = repo.id
    assert client.get(f"/api/repos/{repo_id}/flaky-tests").json() == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
    }
    assert client.get(f"/api/repos/{repo_id}/flaky/summary").json() == {
        "flaky": 0,
        "failing": 0,
        "stable": 0,
        "insufficient_data": 0,
        "absent_from_default_branch": 0,
        "default_branch": "main",
        "computed_at": None,
    }


def test_recompute_reuses_active_job(client, seeded):
    url = f"/api/repos/{seeded.repo_id}/flaky/recompute"
    first = client.post(url)
    second = client.post(url)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert first.json()["status"] == "queued"
    other = client.post(f"/api/repos/{seeded.other_id}/flaky/recompute").json()
    assert other["job_id"] != first.json()["job_id"]


def test_recompute_then_worker_scores_tests(client, clean_db, fake_github):
    with Session(clean_db) as db:
        repo = add_repo(db, 4, "live")
        case = add_case(db, repo, "test_inventory_sync_is_flaky")
        run = models.WorkflowRun(
            repo_id=repo.id,
            github_run_id=1,
            workflow_name="CI",
            head_sha="a" * 40,
            head_branch="main",
            event="push",
            status="completed",
            created_at=when(1),
        )
        db.add(run)
        db.flush()
        for variant, status in (("py3.11", "passed"), ("py3.12", "failed")):
            db.add(
                models.TestResult(
                    test_case_id=case.id, run_id=run.id, variant=variant, status=status
                )
            )
        db.commit()
        repo_id, case_id = repo.id, case.id

    job = client.post(f"/api/repos/{repo_id}/flaky/recompute").json()
    assert run_once(sessionmaker(clean_db), lambda: fake_github)
    assert client.get(f"/api/jobs/{job['job_id']}").json()["status"] == "done"
    rows = client.get(f"/api/repos/{repo_id}/flaky-tests").json()["items"]
    assert [row["test_id"] for row in rows] == [case_id]
    assert client.get(f"/api/tests/{case_id}").json()["flaky"]["flaky_commits"] == ["a" * 7]


def test_detail_includes_flaky_score(client, seeded):
    scored = client.get(f"/api/tests/{seeded.ids['high']}").json()
    assert scored["flaky"]["state"] == "flaky"
    assert scored["flaky"]["score"] == 0.9
    assert scored["flaky"]["reasons"] == ["Reason for test_flaky_high"]
    assert scored["name"] == "test_flaky_high"
    assert "by_variant" in scored and "total" in scored
    unscored = client.get(f"/api/tests/{seeded.ids['unscored']}").json()
    assert unscored["flaky"] is None


def test_unknown_repo_returns_404(client, clean_db):
    assert client.get("/api/repos/999999/flaky-tests").status_code == 404
    assert client.get("/api/repos/999999/flaky/summary").status_code == 404
    assert client.post("/api/repos/999999/flaky/recompute").status_code == 404


def test_list_uses_constant_number_of_statements(client, clean_db):
    with Session(clean_db) as db:
        repo = add_repo(db, 5, "many")
        for index in range(20):
            add_case(db, repo, f"test_{index:02d}", "flaky", 0.5, index)
        db.commit()
        repo_id = repo.id

    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(clean_db, "before_cursor_execute", record)
    try:
        response = client.get(
            f"/api/repos/{repo_id}/flaky-tests",
            params={"q": "test_", "sort": "last_failure", "page_size": 100},
        )
    finally:
        event.remove(clean_db, "before_cursor_execute", record)
    assert response.status_code == 200
    assert len(response.json()["items"]) == 20
    # Repository check, total count and page; failure groups and last failures are joined.
    assert len(statements) == 3
