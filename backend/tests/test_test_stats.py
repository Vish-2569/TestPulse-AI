from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models

V11 = "test-results-py3.11"
V12 = "test-results-py3.12"
STABLE = "test_total"
FLAKY = "test_inventory_sync_is_flaky"
MIXED = "test_Checkout_Flow"
SKIPPED = "test_format_currency"


def when(day):
    return datetime(2026, 1, day, 12, tzinfo=UTC)


def parse(value):
    return None if value is None else datetime.fromisoformat(value)


def make_run(db, repo, number, branch):
    run = models.WorkflowRun(
        repo_id=repo.id,
        github_run_id=1000 + number,
        workflow_name="CI",
        head_sha=f"{number:040x}",
        head_branch=branch,
        event="push",
        status="completed",
        conclusion="success",
        created_at=when(number),
    )
    db.add(run)
    return run


def make_case(db, repo, classname, name):
    case = models.TestCase(repo_id=repo.id, classname=classname, name=name)
    db.add(case)
    return case


@pytest.fixture
def seeded(clean_db):
    with Session(clean_db) as db:
        repo = models.Repository(github_id=4242, owner="example", name="shop")
        db.add(repo)
        db.flush()
        runs = {
            1: make_run(db, repo, 1, "main"),
            2: make_run(db, repo, 2, "main"),
            3: make_run(db, repo, 3, "main"),
            4: make_run(db, repo, 4, "scenario/x"),
        }
        cases = {
            STABLE: make_case(db, repo, "tests.test_cart", STABLE),
            FLAKY: make_case(db, repo, "tests.test_flaky", FLAKY),
            MIXED: make_case(db, repo, "tests.test_checkout", MIXED),
            SKIPPED: make_case(db, repo, "tests.test_money", SKIPPED),
        }
        db.flush()

        def result(name, run, variant, status, duration=None, kind=None, message=None):
            db.add(
                models.TestResult(
                    test_case_id=cases[name].id,
                    run_id=runs[run].id,
                    variant=variant,
                    status=status,
                    duration_ms=duration,
                    failure_type=kind,
                    failure_message=message,
                )
            )

        durations = {1: (10, 20), 2: (30, 40), 3: (50, 60), 4: (70, 80)}
        for run, (first, second) in durations.items():
            result(STABLE, run, V11, "passed", first)
            result(STABLE, run, V12, "passed", second)

        result(FLAKY, 1, V11, "passed")
        result(FLAKY, 1, V12, "failed", kind="Failed", message="x" * 600)
        result(FLAKY, 2, V11, "passed")
        result(FLAKY, 2, V12, "passed")
        result(FLAKY, 3, V11, "failed", kind="Failed", message="Simulated inventory sync timeout")
        result(FLAKY, 3, V12, "passed")
        result(FLAKY, 4, V11, "error", kind="RuntimeError", message="boom")
        result(FLAKY, 4, V12, "passed")

        # Skipped durations must not affect the percentiles.
        result(MIXED, 1, V11, "skipped", 999)
        result(MIXED, 1, V12, "passed", 100)
        result(MIXED, 2, V11, "skipped", 999)
        result(MIXED, 2, V12, "passed", 300)
        result(MIXED, 3, V11, "failed", 500, kind="AssertionError", message="assert 1 == 2")
        result(MIXED, 3, V12, "passed")

        result(SKIPPED, 3, V11, "skipped", 5)
        result(SKIPPED, 3, V12, "skipped", 5)
        db.commit()
        return SimpleNamespace(
            repo_id=repo.id,
            case_ids={name: case.id for name, case in cases.items()},
            run_ids={number: run.id for number, run in runs.items()},
        )


def stats_by_name(client, seeded, **params):
    response = client.get(f"/api/repos/{seeded.repo_id}/tests", params=params)
    assert response.status_code == 200
    return {row["name"]: row for row in response.json()}


def counts(row):
    return tuple(row[key] for key in ("total", "passed", "failed", "error", "skipped"))


def test_counts_are_exact(client, seeded):
    stats = stats_by_name(client, seeded)
    assert counts(stats[STABLE]) == (8, 8, 0, 0, 0)
    assert counts(stats[FLAKY]) == (8, 5, 2, 1, 0)
    assert counts(stats[MIXED]) == (6, 3, 1, 0, 2)
    assert counts(stats[SKIPPED]) == (2, 0, 0, 0, 2)
    assert stats[STABLE]["classname"] == "tests.test_cart"
    assert stats[STABLE]["test_case_id"] == seeded.case_ids[STABLE]


def test_pass_rate_excludes_skipped(client, seeded):
    stats = stats_by_name(client, seeded)
    assert stats[STABLE]["pass_rate"] == 1.0
    assert stats[FLAKY]["pass_rate"] == 0.625
    assert stats[MIXED]["pass_rate"] == 0.75
    assert stats[SKIPPED]["pass_rate"] is None


def test_branch_filter(client, seeded):
    stats = stats_by_name(client, seeded, branch="main")
    assert counts(stats[STABLE]) == (6, 6, 0, 0, 0)
    assert counts(stats[FLAKY]) == (6, 4, 2, 0, 0)
    assert stats[FLAKY]["pass_rate"] == 0.6667
    assert stats[STABLE]["last_run_at"] == stats[MIXED]["last_run_at"]
    assert parse(stats[STABLE]["last_run_at"]) == when(3)
    assert list(stats_by_name(client, seeded, branch="scenario/x")) == [FLAKY, STABLE]


def test_sorting(client, seeded):
    def names(sort):
        return list(stats_by_name(client, seeded, sort=sort))

    assert names("name") == [MIXED, SKIPPED, FLAKY, STABLE]
    assert names("pass_rate") == [FLAKY, MIXED, STABLE, SKIPPED]
    assert names("failures") == [FLAKY, MIXED, SKIPPED, STABLE]
    response = client.get(f"/api/repos/{seeded.repo_id}/tests", params={"sort": "random"})
    assert response.status_code == 422


def test_search_is_case_insensitive(client, seeded):
    def names(search):
        return list(stats_by_name(client, seeded, search=search))

    assert names("CHECKOUT") == [MIXED]
    assert names("MONEY") == [SKIPPED]
    assert names("Inventory_Sync") == [FLAKY]
    assert names("%") == []


def test_limit_and_offset(client, seeded):
    assert list(stats_by_name(client, seeded, limit=2, offset=1)) == [SKIPPED, FLAKY]


def test_history(client, seeded):
    url = f"/api/tests/{seeded.case_ids[FLAKY]}/history"
    # The repository's default branch (main) unless ?branch= is given; newest first.
    rows = client.get(url).json()
    assert [(row["run_id"], row["variant"], row["status"]) for row in rows] == [
        (seeded.run_ids[3], V11, "failed"),
        (seeded.run_ids[3], V12, "passed"),
        (seeded.run_ids[2], V11, "passed"),
        (seeded.run_ids[2], V12, "passed"),
        (seeded.run_ids[1], V11, "passed"),
        (seeded.run_ids[1], V12, "failed"),
    ]
    assert {row["head_branch"] for row in rows} == {"main"}
    assert rows[-1]["failure_message"] == "x" * 500
    newest = rows[0]
    assert newest["short_sha"] == newest["head_sha"][:7] == f"{3:040x}"[:7]
    assert newest["html_url"].endswith(f"/actions/runs/{newest['github_run_id']}")
    assert newest["run_number"] is None and newest["run_attempt"] == 1

    other = client.get(url, params={"branch": "scenario/x"}).json()
    assert [(row["run_id"], row["variant"], row["status"]) for row in other] == [
        (seeded.run_ids[4], V11, "error"),
        (seeded.run_ids[4], V12, "passed"),
    ]
    assert other[0]["github_run_id"] == 1004 and other[0]["head_branch"] == "scenario/x"
    assert parse(other[0]["run_created_at"]) == when(4)
    assert other[0]["failure_type"] == "RuntimeError"

    page = client.get(url, params={"limit": 2, "offset": 2}).json()
    assert [(row["run_id"], row["variant"]) for row in page] == [
        (seeded.run_ids[2], V11),
        (seeded.run_ids[2], V12),
    ]
    assert len(client.get(url, params={"limit": 3}).json()) == 3
    assert client.get(url, params={"limit": 201}).status_code == 422


def test_detail_by_variant(client, seeded):
    def detail(name, **params):
        response = client.get(f"/api/tests/{seeded.case_ids[name]}", params=params)
        assert response.status_code == 200
        return response.json()

    def variants(body):
        return {row["variant"]: (*counts(row), row["pass_rate"]) for row in body["by_variant"]}

    flaky = detail(FLAKY)
    assert counts(flaky) == (8, 5, 2, 1, 0)
    assert variants(flaky) == {V11: (4, 2, 1, 1, 0, 0.5), V12: (4, 3, 1, 0, 0, 0.75)}
    assert variants(detail(FLAKY, branch="main")) == {
        V11: (3, 2, 1, 0, 0, 0.6667),
        V12: (3, 2, 1, 0, 0, 0.6667),
    }
    assert variants(detail(MIXED)) == {V11: (3, 0, 1, 0, 2, 0.0), V12: (3, 3, 0, 0, 0, 1.0)}
    empty = detail(SKIPPED, branch="scenario/x")
    assert counts(empty) == (0, 0, 0, 0, 0)
    assert empty["by_variant"] == []
    assert empty["last_status"] is None


def test_duration_percentiles(client, seeded):
    stats = stats_by_name(client, seeded)
    assert (stats[STABLE]["median_duration_ms"], stats[STABLE]["p90_duration_ms"]) == (45, 73)
    assert (stats[MIXED]["median_duration_ms"], stats[MIXED]["p90_duration_ms"]) == (300, 460)
    assert stats[FLAKY]["median_duration_ms"] is None
    assert stats[SKIPPED]["p90_duration_ms"] is None
    main = stats_by_name(client, seeded, branch="main")
    assert (main[STABLE]["median_duration_ms"], main[STABLE]["p90_duration_ms"]) == (35, 55)


def test_last_status_and_timestamps(client, seeded):
    stats = stats_by_name(client, seeded)
    expected = {
        STABLE: ("passed", when(4), None),
        FLAKY: ("error", when(4), when(4)),
        MIXED: ("failed", when(3), when(3)),
        SKIPPED: ("skipped", when(3), None),
    }
    for name, values in expected.items():
        row = stats[name]
        assert (
            row["last_status"],
            parse(row["last_run_at"]),
            parse(row["last_failed_at"]),
        ) == values
    main = stats_by_name(client, seeded, branch="main")[FLAKY]
    assert (main["last_status"], parse(main["last_failed_at"])) == ("failed", when(3))


def test_unknown_repo_and_test_return_404(client, seeded):
    assert client.get("/api/repos/999999/tests").status_code == 404
    assert client.get("/api/tests/999999").status_code == 404
    assert client.get("/api/tests/999999/history").status_code == 404


def test_list_uses_constant_number_of_statements(client, clean_db):
    with Session(clean_db) as db:
        repo = models.Repository(github_id=777, owner="example", name="many")
        db.add(repo)
        db.flush()
        run = make_run(db, repo, 1, "main")
        cases = [make_case(db, repo, "tests.test_bulk", f"test_{index:02d}") for index in range(20)]
        db.flush()
        for index, case in enumerate(cases):
            db.add(
                models.TestResult(
                    test_case_id=case.id,
                    run_id=run.id,
                    variant=V11,
                    status="passed",
                    duration_ms=index,
                )
            )
        db.commit()
        repo_id = repo.id

    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(clean_db, "before_cursor_execute", record)
    try:
        response = client.get(f"/api/repos/{repo_id}/tests")
    finally:
        event.remove(clean_db, "before_cursor_execute", record)
    assert response.status_code == 200
    assert len(response.json()) == 20
    assert len(statements) <= 3
