"""Runs list, branches and run detail with failure triage. Lists use a fixed number of queries."""

from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import Job, Repository, TestResult, WorkflowRun
from app.services.failure_queries import SHORT_SHA, failure_triage, run_failures
from app.services.repo_summary import html_url

ConclusionFilter = Literal["success", "failure", "cancelled", "all"]
FAILED = ("failed", "error")


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _test_counts(db: Session, run_ids: list[int]) -> dict[int, dict]:
    rows = db.execute(
        select(
            TestResult.run_id,
            func.count().filter(TestResult.status == "passed").label("passed"),
            func.count().filter(TestResult.status.in_(FAILED)).label("failed"),
            func.count().filter(TestResult.status == "skipped").label("skipped"),
        )
        .where(TestResult.run_id.in_(run_ids))
        .group_by(TestResult.run_id)
    ).mappings()
    return {
        row["run_id"]: {key: row[key] for key in ("passed", "failed", "skipped")} for row in rows
    }


def _triage_counts(db: Session, run_ids: list[int]) -> dict[int, dict]:
    """Distinct failure groups per run and label (a group has one label within a run)."""
    triage = failure_triage(run_ids)
    rows = db.execute(
        select(triage.c.run_id, triage.c.triage, func.count(triage.c.group_id.distinct())).group_by(
            triage.c.run_id, triage.c.triage
        )
    ).all()
    counts: dict[int, dict] = {}
    for run_id, label, count in rows:
        counts.setdefault(run_id, {})[label] = count
    return counts


def _item(repo: Repository, run: WorkflowRun, tests: dict | None, triage: dict | None) -> dict:
    return {
        "id": run.id,
        "github_run_id": run.github_run_id,
        "run_number": run.run_number,
        "run_attempt": run.run_attempt,
        "workflow_name": run.workflow_name,
        "branch": run.head_branch,
        "event": run.event,
        "head_sha": run.head_sha,
        "short_sha": run.head_sha[:SHORT_SHA],
        "status": run.status,
        "conclusion": run.conclusion,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "duration_seconds": run.duration_s,
        "html_url": html_url(repo, run.github_run_id, run.run_attempt),
        "tests": tests,
        "triage": triage or {},
    }


def list_runs(
    db: Session,
    repo: Repository,
    *,
    branch: str | None,
    conclusion: ConclusionFilter,
    event: str | None,
    status: str | None = None,
    page: int,
    page_size: int,
) -> dict:
    """Newest first. Four queries whatever the page size: count, page, test counts, triage."""
    query = select(WorkflowRun).where(WorkflowRun.repo_id == repo.id)
    if branch:
        query = query.where(WorkflowRun.head_branch == branch)
    if conclusion != "all":
        query = query.where(WorkflowRun.conclusion == conclusion)
    if event:
        query = query.where(WorkflowRun.event == event)
    if status:
        query = query.where(WorkflowRun.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    runs = db.scalars(
        query.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    run_ids = [run.id for run in runs]
    tests = _test_counts(db, run_ids) if run_ids else {}
    triage = _triage_counts(db, run_ids) if run_ids else {}
    items = [_item(repo, run, tests.get(run.id), triage.get(run.id)) for run in runs]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def list_branches(db: Session, repo: Repository) -> list[dict]:
    """Branches with runs: the default branch first, then by number of runs."""
    rows = db.execute(
        select(
            WorkflowRun.head_branch.label("name"),
            func.count().label("runs"),
            func.max(WorkflowRun.created_at).label("last_run_at"),
        )
        .where(WorkflowRun.repo_id == repo.id, WorkflowRun.head_branch.is_not(None))
        .group_by(WorkflowRun.head_branch)
    ).mappings()
    branches = [{**row, "is_default": row["name"] == repo.default_branch} for row in rows]
    return sorted(branches, key=lambda item: (not item["is_default"], -item["runs"], item["name"]))


def _job(repo: Repository, run: WorkflowRun, job: Job) -> dict:
    duration = None
    if job.started_at and job.completed_at:
        duration = max(0, int((job.completed_at - job.started_at).total_seconds()))
    return {
        "id": job.id,
        "run_id": job.run_id,
        "github_job_id": job.github_job_id,
        "name": job.name,
        "status": job.status,
        "conclusion": job.conclusion,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "failed_step": job.failed_step,
        "duration_seconds": duration,
        "html_url": f"https://github.com/{repo.owner}/{repo.name}/actions/runs/"
        f"{run.github_run_id}/job/{job.github_job_id}",
    }


def _variants(db: Session, run_id: int) -> list[dict]:
    rows = db.execute(
        select(
            TestResult.variant,
            func.count().filter(TestResult.status == "passed").label("passed"),
            func.count().filter(TestResult.status.in_(FAILED)).label("failed"),
            func.count().filter(TestResult.status == "skipped").label("skipped"),
            func.count().label("total"),
            func.sum(TestResult.duration_ms).label("duration_ms"),
        )
        .where(TestResult.run_id == run_id)
        .group_by(TestResult.variant)
        .order_by(TestResult.variant)
    ).mappings()
    return [dict(row) for row in rows]


def build_verdict(
    *,
    conclusion: str | None,
    tests: dict | None,
    executed_tests: int,
    failures: list[dict],
    failed_jobs: list[str],
) -> dict:
    """A one-line triage verdict. It never calls a red run safe: at most "likely"."""

    def verdict(kind: str, text: str) -> dict:
        return {"kind": kind, "text": text, "failed_jobs": failed_jobs}

    jobs = ", ".join(failed_jobs)
    if tests is None:
        text = "No test results for this run (e.g. failed before tests ran)."
        return verdict("no_test_data", f"{text} Failed jobs: {jobs}." if jobs else text)
    if tests["failed"] == 0:
        passed = (
            "The only test passed" if executed_tests == 1 else f"All {executed_tests} tests passed"
        )
        if conclusion == "failure":
            where = f" in: {jobs}" if jobs else ""
            return verdict(
                "needs_attention",
                f"{passed}, but the run failed{where}. Investigate before merging.",
            )
        return verdict("passed", f"{passed}.")
    if not failures:
        return verdict(
            "needs_attention",
            f"{_plural(tests['failed'], 'test failure')} not triaged yet: "
            "investigate before merging.",
        )
    groups: dict[str, set[int]] = {}
    for failure in failures:
        groups.setdefault(failure["triage"], set()).add(failure["group_id"])
    counts = {label: len(ids) for label, ids in groups.items()}
    if set(counts) == {"known_flaky"}:
        flaky = counts["known_flaky"]
        lead = (
            "The only failure is a known flaky test."
            if flaky == 1
            else f"All {flaky} failures are known flaky tests."
        )
        return verdict("all_known_flaky", f"{lead} A re-run will likely pass.")
    parts = [
        f"{counts['new']} new" if counts.get("new") else None,
        _plural(counts["regression"], "regression") if counts.get("regression") else None,
        f"{counts['seen_before']} seen before" if counts.get("seen_before") else None,
        f"{counts['known_flaky']} known flaky" if counts.get("known_flaky") else None,
    ]
    summary = ", ".join(part for part in parts if part)
    return verdict("needs_attention", f"{summary}: investigate before merging.")


def run_detail(db: Session, run_id: int) -> dict | None:
    run = db.get(WorkflowRun, run_id, options=[selectinload(WorkflowRun.jobs)])
    if run is None:
        return None
    repo = db.get(Repository, run.repo_id)
    tests = _test_counts(db, [run.id]).get(run.id)
    triage = _triage_counts(db, [run.id]).get(run.id)
    failures = run_failures(db, run.id)
    executed_tests = db.scalar(
        select(func.count(TestResult.test_case_id.distinct())).where(
            TestResult.run_id == run.id, TestResult.status != "skipped"
        )
    )
    failed_jobs = [job.name for job in run.jobs if job.conclusion == "failure"]
    return {
        **_item(repo, run, tests, triage),
        "jobs": [_job(repo, run, job) for job in run.jobs],
        "variants": _variants(db, run.id),
        "failures": failures,
        "verdict": build_verdict(
            conclusion=run.conclusion,
            tests=tests,
            executed_tests=executed_tests or 0,
            failures=failures,
            failed_jobs=failed_jobs,
        ),
    }
