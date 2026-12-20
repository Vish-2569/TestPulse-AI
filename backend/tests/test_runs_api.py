"""Runs list, branches and run detail with failure triage and verdicts."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models
from app.ai.rules import RULES_MODEL, RULES_VERSION
from app.services.run_reports import build_verdict

START = datetime(2026, 3, 1, 12, tzinfo=UTC)
V11, V12 = "py3.11", "py3.12"
TESTS = ("test_a", "test_b", "test_c", "test_flaky")


@dataclass
class Scenario:
    repo_id: int
    runs: dict[int, int] = field(default_factory=dict)  # run number -> run id
    groups: dict[str, int] = field(default_factory=dict)
    tests: dict[str, int] = field(default_factory=dict)


class Builder:
    def __init__(self, db: Session, github_id: int = 61) -> None:
        self.db = db
        self.repo = models.Repository(github_id=github_id, owner="acme", name="shop")
        db.add(self.repo)
        db.flush()
        self.cases = {}
        for name in TESTS:
            case = models.TestCase(repo_id=self.repo.id, classname="tests.test_shop", name=name)
            db.add(case)
            db.flush()
            self.cases[name] = case
        self.groups: dict[str, models.FailureGroup] = {}
        self.job_ids = github_id * 1000
        # Run ids are globally unique on GitHub, so each repository gets its own range.
        self.run_id_base = 7000 if github_id == 61 else github_id * 1000 + 500

    def run(self, number, *, branch="main", event="push", conclusion="failure", status="completed"):
        run = models.WorkflowRun(
            repo_id=self.repo.id,
            github_run_id=self.run_id_base + number,
            run_number=number,
            workflow_name="CI",
            head_sha=f"{number:x}abcdef" + "0" * 32,
            head_branch=branch,
            event=event,
            status=status,
            conclusion=conclusion,
            created_at=START + timedelta(days=number),
            started_at=START + timedelta(days=number, seconds=5),
            completed_at=START + timedelta(days=number, minutes=2),
            duration_s=115,
        )
        self.db.add(run)
        self.db.flush()
        return run

    def job(self, run, name, conclusion, seconds=60):
        self.job_ids += 1
        started = run.created_at + timedelta(seconds=10)
        self.db.add(
            models.Job(
                run_id=run.id,
                github_job_id=self.job_ids,
                name=name,
                status="completed",
                conclusion=conclusion,
                started_at=started,
                completed_at=started + timedelta(seconds=seconds),
                failed_step="Run" if conclusion == "failure" else None,
            )
        )

    def results(self, run, failing=(), skipped=()):
        """Every test on both variants; (test, variant) pairs in `failing` fail."""
        stored = {}
        for name in TESTS:
            for variant in (V11, V12):
                status = "passed"
                if (name, variant) in failing:
                    status = "failed"
                elif (name, variant) in skipped:
                    status = "skipped"
                result = models.TestResult(
                    test_case_id=self.cases[name].id,
                    run_id=run.id,
                    variant=variant,
                    status=status,
                    duration_ms=100,
                )
                self.db.add(result)
                stored[(name, variant)] = result
        self.db.flush()
        return stored

    def fail(self, run, results, name, variant, *, reopened=False):
        group = self.groups.get(name)
        if group is None:
            group = models.FailureGroup(
                repo_id=self.repo.id,
                fingerprint=f"{len(self.groups):016x}",
                kind="test",
                test_case_id=self.cases[name].id,
                title=f"{name} failed",
                signature=f"{name} failed",
                first_seen_at=run.created_at,
                last_seen_at=run.created_at,
            )
            self.db.add(group)
            self.db.flush()
            self.groups[name] = group
        group.occurrence_count += 1
        self.db.add(
            models.Failure(
                group_id=group.id,
                run_id=run.id,
                test_result_id=results[(name, variant)].id,
                source="junit",
                source_key=f"{name}:{variant}",
                variant=variant,
                excerpt=f"{name} failed",
                reopened_group=reopened,
            )
        )

    def flaky(self, name):
        self.db.add(
            models.FlakyScore(
                test_case_id=self.cases[name].id,
                state="flaky",
                is_flaky=True,
                score=0.8,
                runs_considered=10,
                failures=3,
                flips=4,
                flip_rate=0.4,
            )
        )

    def rules_category(self, name, category):
        self.db.add(
            models.AIAnalysis(
                failure_group_id=self.groups[name].id,
                source="rules",
                rule_id="seeded",
                model=RULES_MODEL,
                prompt_version=RULES_VERSION,
                status="verified",
                category=category,
                attempts=0,
                prompt_hash="0" * 64,
                latency_ms=0,
                excerpt_source="junit",
            )
        )


@pytest.fixture
def scenario(clean_db) -> Scenario:
    with Session(clean_db, expire_on_commit=False) as db:
        b = Builder(db)
        runs = {}
        # 1: three failures, all first occurrences.
        runs[1] = b.run(1)
        r1 = b.results(runs[1], failing={("test_flaky", V11), ("test_b", V11), ("test_c", V12)})
        for name, variant in (("test_flaky", V11), ("test_b", V11), ("test_c", V12)):
            b.fail(runs[1], r1, name, variant)
        b.job(runs[1], "tests (3.11)", "failure")
        b.job(runs[1], "tests (3.12)", "failure")
        # 2: the flaky test fails on both variants: one group, known flaky.
        runs[2] = b.run(2)
        r2 = b.results(runs[2], failing={("test_flaky", V11), ("test_flaky", V12)})
        b.fail(runs[2], r2, "test_flaky", V11)
        b.fail(runs[2], r2, "test_flaky", V12)
        # 3: a pull request with every label. test_a and test_b are also scored flaky, so the
        # priority (regression > new > known_flaky) decides their labels.
        runs[3] = b.run(3, branch="feature/x", event="pull_request")
        failing = {("test_a", V12), ("test_b", V11), ("test_c", V12), ("test_flaky", V11)}
        r3 = b.results(runs[3], failing=failing, skipped={("test_a", V11)})
        b.fail(runs[3], r3, "test_a", V12)
        b.fail(runs[3], r3, "test_b", V11, reopened=True)
        b.fail(runs[3], r3, "test_c", V12)
        b.fail(runs[3], r3, "test_flaky", V11)
        b.job(runs[3], "tests (3.11)", "failure", seconds=95)
        b.job(runs[3], "tests (3.12)", "failure")
        # 4: green.
        runs[4] = b.run(4, conclusion="success")
        b.results(runs[4])
        b.job(runs[4], "tests", "success")
        # 5: failed before the tests ran.
        runs[5] = b.run(5, event="schedule")
        b.job(runs[5], "build", "failure")
        b.job(runs[5], "lint", "failure")
        b.job(runs[5], "tests", "skipped")
        # 6: cancelled without anything.
        runs[6] = b.run(6, conclusion="cancelled")
        # 7: every test passed, but lint failed.
        runs[7] = b.run(7)
        b.results(runs[7])
        b.job(runs[7], "lint", "failure")
        # 8: a failed test that grouping has not processed yet.
        runs[8] = b.run(8)
        b.results(runs[8], failing={("test_c", V11)})
        for name in ("test_a", "test_b", "test_flaky"):
            b.flaky(name)
        b.rules_category("test_a", "test_assertion")
        db.commit()
        return Scenario(
            repo_id=b.repo.id,
            runs={number: run.id for number, run in runs.items()},
            groups={name: group.id for name, group in b.groups.items()},
            tests={name: case.id for name, case in b.cases.items()},
        )


def run_numbers(client, scenario, **params):
    response = client.get(f"/api/repos/{scenario.repo_id}/runs", params=params)
    assert response.status_code == 200, response.text
    return [item["run_number"] for item in response.json()["items"]]


def detail(client, scenario, number):
    response = client.get(f"/api/runs/{scenario.runs[number]}")
    assert response.status_code == 200, response.text
    return response.json()


# ----------------------------------------------------------------------------- list


def test_list_items_are_newest_first_with_tests_and_triage(client, scenario):
    page = client.get(f"/api/repos/{scenario.repo_id}/runs").json()
    assert (page["total"], page["page"], page["page_size"]) == (8, 1, 20)
    items = {item["run_number"]: item for item in page["items"]}
    assert [item["run_number"] for item in page["items"]] == [8, 7, 6, 5, 4, 3, 2, 1]
    pr = items[3]
    assert pr["id"] == scenario.runs[3]
    assert (pr["branch"], pr["event"], pr["workflow_name"]) == ("feature/x", "pull_request", "CI")
    assert pr["short_sha"] == "3abcdef" and len(pr["head_sha"]) == 39
    assert (pr["status"], pr["conclusion"], pr["duration_seconds"]) == ("completed", "failure", 115)
    assert pr["html_url"] == "https://github.com/acme/shop/actions/runs/7003"
    assert pr["tests"] == {"passed": 3, "failed": 4, "skipped": 1}
    assert pr["triage"] == {"new": 1, "regression": 1, "known_flaky": 1, "seen_before": 1}
    # Two failures of one flaky test are one known-flaky group.
    assert items[2]["triage"] == {"new": 0, "regression": 0, "known_flaky": 1, "seen_before": 0}
    assert items[1]["triage"]["new"] == 3
    assert items[5]["tests"] is None
    assert items[5]["triage"] == {"new": 0, "regression": 0, "known_flaky": 0, "seen_before": 0}
    assert items[4]["tests"] == {"passed": 8, "failed": 0, "skipped": 0}


def test_list_filters(client, scenario):
    assert run_numbers(client, scenario, branch="feature/x") == [3]
    assert run_numbers(client, scenario, branch="main") == [8, 7, 6, 5, 4, 2, 1]
    assert run_numbers(client, scenario, conclusion="success") == [4]
    assert run_numbers(client, scenario, conclusion="cancelled") == [6]
    assert run_numbers(client, scenario, conclusion="failure") == [8, 7, 5, 3, 2, 1]
    assert run_numbers(client, scenario, conclusion="all") == [8, 7, 6, 5, 4, 3, 2, 1]
    assert run_numbers(client, scenario, event="schedule") == [5]
    assert run_numbers(client, scenario, event="push", conclusion="failure", branch="main") == [
        8,
        7,
        2,
        1,
    ]
    assert run_numbers(client, scenario, branch="nope") == []
    url = f"/api/repos/{scenario.repo_id}/runs"
    assert client.get(url, params={"conclusion": "bogus"}).status_code == 422
    assert client.get(url, params={"page_size": 101}).status_code == 422
    assert client.get(url, params={"page": 0}).status_code == 422


def test_list_pagination_and_total(client, scenario):
    url = f"/api/repos/{scenario.repo_id}/runs"
    page = client.get(url, params={"page": 2, "page_size": 3}).json()
    assert [item["run_number"] for item in page["items"]] == [5, 4, 3]
    assert (page["total"], page["page"], page["page_size"]) == (8, 2, 3)
    last = client.get(url, params={"page": 3, "page_size": 3, "conclusion": "failure"}).json()
    assert ([item["run_number"] for item in last["items"]], last["total"]) == ([], 6)


def test_branches_with_run_counts_default_first(client, scenario):
    response = client.get(f"/api/repos/{scenario.repo_id}/branches")
    assert response.status_code == 200
    branches = response.json()
    assert [(b["name"], b["runs"], b["is_default"]) for b in branches] == [
        ("main", 7, True),
        ("feature/x", 1, False),
    ]
    assert branches[1]["last_run_at"].startswith("2026-03-04")


def test_unknown_ids_return_404(client, clean_db):
    assert client.get("/api/repos/999999/runs").status_code == 404
    assert client.get("/api/repos/999999/branches").status_code == 404
    assert client.get("/api/runs/999999").status_code == 404


def test_list_uses_a_constant_number_of_statements(client, clean_db):
    def statements_for(github_id, run_count):
        with Session(clean_db) as db:
            b = Builder(db, github_id=github_id)
            for number in range(1, run_count + 1):
                run = b.run(number)
                results = b.results(run, failing={("test_a", V11), ("test_flaky", V12)})
                b.fail(run, results, "test_a", V11)
                b.fail(run, results, "test_flaky", V12)
                b.job(run, "tests", "failure")
            db.commit()
            repo_id = b.repo.id
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(clean_db, "before_cursor_execute", record)
        try:
            response = client.get(f"/api/repos/{repo_id}/runs")
        finally:
            event.remove(clean_db, "before_cursor_execute", record)
        assert response.status_code == 200
        assert len(response.json()["items"]) == run_count
        return len(statements)

    few, many = statements_for(62, 2), statements_for(63, 20)
    assert few == many <= 5


# ----------------------------------------------------------------------------- detail


def test_detail_has_jobs_and_per_variant_summary(client, scenario):
    data = detail(client, scenario, 3)
    assert data["run_number"] == 3 and data["triage"]["regression"] == 1
    jobs = {job["name"]: job for job in data["jobs"]}
    assert set(jobs) == {"tests (3.11)", "tests (3.12)"}
    slow = jobs["tests (3.11)"]
    assert (slow["conclusion"], slow["duration_seconds"]) == ("failure", 95)
    assert slow["html_url"] == (
        f"https://github.com/acme/shop/actions/runs/7003/job/{slow['github_job_id']}"
    )
    assert data["variants"] == [
        {
            "variant": V11,
            "passed": 1,
            "failed": 2,
            "skipped": 1,
            "total": 4,
            "duration_ms": 400,
        },
        {
            "variant": V12,
            "passed": 2,
            "failed": 2,
            "skipped": 0,
            "total": 4,
            "duration_ms": 400,
        },
    ]


def test_detail_failures_are_labelled_by_priority(client, scenario):
    failures = detail(client, scenario, 3)["failures"]
    by_test = {failure["test_name"].split("::")[1]: failure for failure in failures}
    # test_b: reopened and scored flaky -> regression; test_a: first occurrence and scored
    # flaky -> new; test_flaky -> known_flaky; test_c: seen in run 1, not flaky -> seen_before.
    assert {name: failure["triage"] for name, failure in by_test.items()} == {
        "test_b": "regression",
        "test_a": "new",
        "test_flaky": "known_flaky",
        "test_c": "seen_before",
    }
    # Most urgent first.
    assert [failure["triage"] for failure in failures] == [
        "regression",
        "new",
        "known_flaky",
        "seen_before",
    ]
    first = by_test["test_a"]
    assert first["group_id"] == scenario.groups["test_a"]
    assert first["test_id"] == scenario.tests["test_a"]
    assert first["title"] == "test_a failed" and first["variant"] == V12
    assert (first["category"], first["category_source"]) == ("test_assertion", "rules")
    assert first["is_first_occurrence"] is True and first["kind"] == "test"
    assert by_test["test_c"]["category"] is None and by_test["test_c"]["category_source"] is None
    # The same group in its first run is "new" there.
    assert {f["triage"] for f in detail(client, scenario, 1)["failures"]} == {"new"}


@pytest.mark.parametrize(
    ("number", "kind", "text"),
    [
        (4, "passed", "All 4 tests passed."),
        (
            2,
            "all_known_flaky",
            "The only failure is a known flaky test. A re-run will likely pass.",
        ),
        (1, "needs_attention", "3 new: investigate before merging."),
        (
            3,
            "needs_attention",
            "1 new, 1 regression, 1 seen before, 1 known flaky: investigate before merging.",
        ),
        (
            5,
            "no_test_data",
            "No test results for this run (e.g. failed before tests ran). Failed jobs: build, lint.",
        ),
        (6, "no_test_data", "No test results for this run (e.g. failed before tests ran)."),
        (
            7,
            "needs_attention",
            "All 4 tests passed, but the run failed in: lint. Investigate before merging.",
        ),
        (8, "needs_attention", "1 test failure not triaged yet: investigate before merging."),
    ],
)
def test_verdicts(client, scenario, number, kind, text):
    verdict = detail(client, scenario, number)["verdict"]
    assert (verdict["kind"], verdict["text"]) == (kind, text)
    assert "safe" not in verdict["text"].lower()


def test_verdict_lists_failed_jobs(client, scenario):
    assert detail(client, scenario, 5)["verdict"]["failed_jobs"] == ["build", "lint"]
    assert detail(client, scenario, 4)["verdict"]["failed_jobs"] == []


def test_verdict_wording_for_several_failures():
    def failures(*pairs):
        return [{"group_id": group, "triage": label} for group, label in pairs]

    tests = {"passed": 5, "failed": 3, "skipped": 0}
    flaky = build_verdict(
        conclusion="failure",
        tests=tests,
        executed_tests=6,
        failures=failures((1, "known_flaky"), (2, "known_flaky"), (2, "known_flaky")),
        failed_jobs=[],
    )
    assert flaky["text"] == "All 2 failures are known flaky tests. A re-run will likely pass."
    regressions = build_verdict(
        conclusion="failure",
        tests=tests,
        executed_tests=6,
        failures=failures((1, "regression"), (2, "regression")),
        failed_jobs=[],
    )
    assert regressions["text"] == "2 regressions: investigate before merging."
    single = build_verdict(
        conclusion="success", tests=tests, executed_tests=1, failures=[], failed_jobs=[]
    )
    assert single["kind"] == "needs_attention"
    one_test = build_verdict(
        conclusion="success",
        tests={"passed": 1, "failed": 0, "skipped": 0},
        executed_tests=1,
        failures=[],
        failed_jobs=[],
    )
    assert one_test == {"kind": "passed", "text": "The only test passed.", "failed_jobs": []}
