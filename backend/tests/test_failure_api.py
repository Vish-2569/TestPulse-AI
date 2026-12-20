from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app import models
from app.services import failure_grouping
from app.services.failure_grouping import process_run_failures
from tests.db_clock import db_time

NOW = datetime.now(UTC)
FLAKY_MESSAGE = "E   Failed: Simulated inventory sync timeout\ntests/test_flaky.py:11: Failed"


class World:
    """Seeds runs, test cases, groups and occurrences directly in the database."""

    def __init__(self, db: Session, github_id: int = 31) -> None:
        self.db = db
        self.repo = models.Repository(github_id=github_id, owner="example", name=f"shop{github_id}")
        db.add(self.repo)
        db.flush()
        self.counter = 0

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    def run(self, *, hours_ago: float, branch: str = "main", started_at=None, conclusion="failure"):
        number = self._next()
        run = models.WorkflowRun(
            repo_id=self.repo.id,
            github_run_id=8000 + number,
            workflow_name="CI",
            head_sha=f"{number:040x}",
            head_branch=branch,
            event="push",
            status="completed",
            conclusion=conclusion,
            created_at=NOW - timedelta(hours=hours_ago),
            started_at=started_at,
        )
        self.db.add(run)
        self.db.flush()
        return run

    def case(self, name: str, classname: str = "tests.test_shop") -> models.TestCase:
        case = models.TestCase(repo_id=self.repo.id, classname=classname, name=name)
        self.db.add(case)
        self.db.flush()
        return case

    def group(self, title, occurrences, *, kind="test", case=None, status="open", **fields):
        runs = [run for run, _ in occurrences]
        newest = max(runs, key=lambda run: (run.created_at, run.id))
        group = models.FailureGroup(
            repo_id=self.repo.id,
            fingerprint=f"{self._next():016x}",
            kind=kind,
            test_case_id=case.id if case else None,
            title=title,
            signature=f"{title}\nsignature",
            status=status,
            occurrence_count=len(occurrences),
            first_seen_at=min(run.created_at for run in runs),
            last_seen_at=newest.created_at,
            last_run_id=newest.id,
            **fields,
        )
        self.db.add(group)
        self.db.flush()
        for run, variant in occurrences:
            self.db.add(
                models.Failure(
                    group_id=group.id,
                    run_id=run.id,
                    source="junit" if kind == "test" else "log",
                    source_key=f"key:{self._next()}",
                    variant=variant,
                    excerpt=f"excerpt of group {group.id} in run {run.id}",
                )
            )
        self.db.flush()
        return group


@pytest.fixture
def seeded(clean_db):
    with Session(clean_db) as db:
        world = World(db)
        old = world.run(hours_ago=72)
        mid = world.run(hours_ago=30)
        feature = world.run(hours_ago=10, branch="feature/x")
        new = world.run(hours_ago=1)
        case_a, case_b = world.case("test_a"), world.case("test_b")
        g1 = world.group(
            "AssertionError: a", [(old, "py3.12"), (mid, "py3.12"), (new, "py3.12")], case=case_a
        )
        g2 = world.group("Failed: b timeout", [(feature, "py3.11"), (new, "py3.12")], case=case_b)
        g3 = world.group("Job failure", [(mid, "tests (3.12)")], kind="job")
        g4 = world.group(
            "Resolved c",
            [(old, "py3.12")],
            case=world.case("test_c"),
            status="resolved",
            resolved_at=NOW - timedelta(hours=50),
        )
        g5 = world.group(
            "Regressed d",
            [(feature, "py3.12")],
            case=world.case("test_d", classname=""),
            reopened_count=1,
        )
        g1.cluster_id = g2.cluster_id = g1.id
        db.add(
            models.FlakyScore(
                test_case_id=case_a.id,
                state="flaky",
                is_flaky=True,
                score=0.42,
                reasons=["Passed and failed on the same commit abc1234"],
            )
        )
        db.commit()
        ids = {
            name: group.id
            for name, group in zip(
                ["g1", "g2", "g3", "g4", "g5"], [g1, g2, g3, g4, g5], strict=True
            )
        }
        runs = {"old": old.id, "mid": mid.id, "feature": feature.id, "new": new.id}
        return SimpleNamespace(repo_id=world.repo.id, ids=ids, runs=runs, case_a=case_a.id)


def listed(client, seeded, **params):
    response = client.get(f"/api/repos/{seeded.repo_id}/failure-groups", params=params)
    assert response.status_code == 200
    return response.json()


def ids_of(seeded, rows):
    names = {group_id: name for name, group_id in seeded.ids.items()}
    return [names[row["id"]] for row in rows]


def test_default_list_and_recent_sort(client, seeded):
    rows = listed(client, seeded)
    assert ids_of(seeded, rows) == ["g1", "g2", "g5", "g3"]
    first = rows[0]
    assert first["test_name"] == "tests.test_shop::test_a"
    assert (first["occurrence_count"], first["status"], first["branches"]) == (3, "open", ["main"])
    assert first["last_run_id"] == seeded.runs["new"]
    assert ids_of(seeded, listed(client, seeded, sort="recent")) == ["g2", "g1", "g5", "g3"]
    assert ids_of(seeded, listed(client, seeded, limit=2, offset=1)) == ["g2", "g5"]


def test_status_and_kind_filters(client, seeded):
    resolved = listed(client, seeded, status="resolved")
    assert ids_of(seeded, resolved) == ["g4"]
    assert len(listed(client, seeded, status="all")) == 5
    jobs = listed(client, seeded, kind="job")
    assert ids_of(seeded, jobs) == ["g3"]
    assert jobs[0]["test_name"] is None and jobs[0]["test_case_id"] is None
    assert ids_of(seeded, listed(client, seeded, kind="test")) == ["g1", "g2", "g5"]
    bad = client.get(f"/api/repos/{seeded.repo_id}/failure-groups", params={"status": "closed"})
    assert bad.status_code == 422


def test_branch_filter_counts_only_that_branch(client, seeded):
    feature = listed(client, seeded, branch="feature/x")
    assert ids_of(seeded, feature) == ["g2", "g5"]
    assert [row["occurrence_count"] for row in feature] == [1, 1]
    assert feature[0]["branches"] == ["feature/x", "main"]
    main = listed(client, seeded, branch="main")
    assert {
        name: row["occurrence_count"] for name, row in zip(ids_of(seeded, main), main, strict=True)
    } == {
        "g1": 3,
        "g2": 1,
        "g3": 1,
    }
    assert listed(client, seeded, branch="nowhere") == []


def test_cluster_filter_and_related_groups(client, seeded):
    cluster = listed(client, seeded, cluster_id=seeded.ids["g1"])
    assert ids_of(seeded, cluster) == ["g1", "g2"]
    detail = client.get(f"/api/failure-groups/{seeded.ids['g1']}").json()
    assert detail["related_groups"] == [
        {
            "id": seeded.ids["g2"],
            "title": "Failed: b timeout",
            "test_name": "tests.test_shop::test_b",
            "occurrence_count": 2,
        },
    ]
    assert client.get(f"/api/failure-groups/{seeded.ids['g3']}").json()["related_groups"] == []


def test_is_new_only_for_recent_first_sightings(client, seeded):
    all_rows = listed(client, seeded, status="all")
    rows = dict(zip(ids_of(seeded, all_rows), all_rows, strict=True))
    assert {name: row["is_new"] for name, row in rows.items()} == {
        "g1": False,
        "g2": True,
        "g3": False,
        "g4": False,
        "g5": True,
    }
    # A collection error has no classname, so only its name is shown.
    assert rows["g5"]["test_name"] == "test_d"


def test_detail_includes_signature_excerpt_and_flaky(client, seeded):
    detail = client.get(f"/api/failure-groups/{seeded.ids['g1']}").json()
    assert detail["signature"] == "AssertionError: a\nsignature"
    assert (
        detail["latest_excerpt"]
        == f"excerpt of group {seeded.ids['g1']} in run {seeded.runs['new']}"
    )
    assert detail["flaky"] == {
        "state": "flaky",
        "score": 0.42,
        "reasons": ["Passed and failed on the same commit abc1234"],
    }
    assert detail["occurrence_count"] == 3 and detail["cluster_id"] == seeded.ids["g1"]
    assert client.get(f"/api/failure-groups/{seeded.ids['g2']}").json()["flaky"] is None


def test_occurrences_newest_first_paginated_and_truncated(client, seeded, clean_db):
    url = f"/api/failure-groups/{seeded.ids['g1']}/occurrences"
    rows = client.get(url).json()
    assert [row["run_id"] for row in rows] == [
        seeded.runs["new"],
        seeded.runs["mid"],
        seeded.runs["old"],
    ]
    assert rows[0]["github_run_id"] > 8000 and rows[0]["head_branch"] == "main"
    assert rows[0]["source"] == "junit" and rows[0]["variant"] == "py3.12"
    page = client.get(url, params={"limit": 1, "offset": 1}).json()
    assert [row["run_id"] for row in page] == [seeded.runs["mid"]]

    with Session(clean_db) as db:
        failure = db.scalars(
            select(models.Failure).where(models.Failure.group_id == seeded.ids["g3"])
        ).one()
        failure.excerpt = "x" * 2500
        db.commit()
    (long_row,) = client.get(f"/api/failure-groups/{seeded.ids['g3']}/occurrences").json()
    assert long_row["excerpt"] == "x" * 2000


def test_patch_resolves_and_reopens(client, seeded, clean_db):
    url = f"/api/failure-groups/{seeded.ids['g1']}"
    resolved = client.patch(url, json={"status": "resolved"})
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    with Session(clean_db) as db:
        assert db.get(models.FailureGroup, seeded.ids["g1"]).resolved_at is not None
    reopened = client.patch(url, json={"status": "open"})
    assert reopened.json()["status"] == "open"
    with Session(clean_db) as db:
        group = db.get(models.FailureGroup, seeded.ids["g1"])
        assert group.resolved_at is None and group.reopened_count == 0
    assert client.patch(url, json={"status": "closed"}).status_code == 422
    assert client.patch("/api/failure-groups/999999", json={"status": "open"}).status_code == 404


@pytest.fixture
def resolved_failure(client, clean_db, fake_github):
    """One processed failure whose group has been resolved through the API."""
    with Session(clean_db) as db:
        world = World(db, github_id=32)
        case = world.case("test_sync", classname="tests.test_flaky")

        def failing_run(**run_fields) -> models.FailureGroup:
            run = world.run(**run_fields)
            db.add(
                models.TestResult(
                    test_case_id=case.id,
                    run_id=run.id,
                    variant="py3.12",
                    status="failed",
                    failure_message=FLAKY_MESSAGE,
                )
            )
            db.commit()
            process_run_failures(db, fake_github, world.repo, run)
            return db.scalars(select(models.FailureGroup)).one()

        group = failing_run(hours_ago=48, started_at=NOW - timedelta(hours=48))
        response = client.patch(f"/api/failure-groups/{group.id}", json={"status": "resolved"})
        assert response.status_code == 200
        db.expire_all()
        yield failing_run


def test_new_run_after_resolution_reopens_group(resolved_failure, clean_db, caplog, monkeypatch):
    # The migration fixture's logging config disables loggers that already exist.
    monkeypatch.setattr(failure_grouping.logger, "disabled", False)
    # The database wrote resolved_at, so "after the resolution" is measured on its clock.
    with Session(clean_db) as db:
        started_at = db_time(db) + timedelta(minutes=10)
    group = resolved_failure(hours_ago=0, started_at=started_at)
    assert (group.status, group.reopened_count, group.resolved_at) == ("open", 1, None)
    assert group.occurrence_count == 2
    assert f"group {group.id} regressed" in caplog.text


def test_old_run_does_not_reopen_group(resolved_failure):
    # started_at is missing, so created_at (a day before the resolution) is used.
    group = resolved_failure(hours_ago=24, started_at=None)
    assert (group.status, group.reopened_count) == ("resolved", 0)
    assert group.resolved_at is not None
    assert group.occurrence_count == 2


def test_run_failures_mark_first_occurrence(client, seeded):
    def rows(run):
        response = client.get(f"/api/runs/{seeded.runs[run]}/failures")
        assert response.status_code == 200
        return {ids_of(seeded, [{"id": row["group_id"]}])[0]: row for row in response.json()}

    old = rows("old")
    assert old["g1"]["is_first_occurrence"] is True
    assert old["g1"]["group_occurrence_count"] == 3 and old["g1"]["group_status"] == "open"
    assert old["g4"]["group_status"] == "resolved"
    new = rows("new")
    assert (new["g1"]["is_first_occurrence"], new["g2"]["is_first_occurrence"]) == (False, False)
    feature = rows("feature")
    assert (feature["g2"]["is_first_occurrence"], feature["g5"]["is_first_occurrence"]) == (
        True,
        True,
    )
    assert (
        feature["g2"]["variant"] == "py3.11"
        and feature["g2"]["test_name"] == "tests.test_shop::test_b"
    )


def test_summary_counts(client, seeded):
    response = client.get(f"/api/repos/{seeded.repo_id}/failure-groups/summary")
    assert response.json() == {
        "open": 4,
        "resolved": 1,
        "new_last_24h": 2,
        "regressed": 1,
        "clusters": 1,
    }


def test_unknown_ids_return_404(client, clean_db):
    assert client.get("/api/repos/999999/failure-groups").status_code == 404
    assert client.get("/api/repos/999999/failure-groups/summary").status_code == 404
    assert client.get("/api/failure-groups/999999").status_code == 404
    assert client.get("/api/failure-groups/999999/occurrences").status_code == 404
    assert client.get("/api/runs/999999/failures").status_code == 404


def test_list_uses_constant_number_of_statements(client, clean_db):
    with Session(clean_db) as db:
        world = World(db, github_id=33)
        run = world.run(hours_ago=2)
        for index in range(20):
            world.group(f"Error {index}", [(run, "py3.12")], case=world.case(f"test_{index}"))
        db.commit()
        repo_id = world.repo.id

    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(clean_db, "before_cursor_execute", record)
    try:
        response = client.get(f"/api/repos/{repo_id}/failure-groups")
    finally:
        event.remove(clean_db, "before_cursor_execute", record)
    assert response.status_code == 200
    assert len(response.json()) == 20
    assert len(statements) <= 3
