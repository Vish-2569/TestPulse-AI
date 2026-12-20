"""Aggregated, read-only statistics for test cases and their results."""

from typing import Literal

from sqlalchemy import Integer, Numeric, Select, case, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlalchemy.orm import Session

from app.models import Repository, TestCase, TestResult, WorkflowRun
from app.services.repo_summary import html_url

EXECUTED = ("passed", "failed", "error")
FAILURES = ("failed", "error")
SortKey = Literal["name", "pass_rate", "failures"]


def _scoped_results(branch: str | None):
    """Results joined to their runs, optionally limited to one branch."""
    query = select(
        TestResult.id,
        TestResult.test_case_id,
        TestResult.variant,
        TestResult.status,
        TestResult.duration_ms,
        WorkflowRun.id.label("run_id"),
        WorkflowRun.created_at.label("run_created_at"),
    ).join(WorkflowRun, WorkflowRun.id == TestResult.run_id)
    if branch is not None:
        query = query.where(WorkflowRun.head_branch == branch)
    return query.subquery("scoped")


def _count(results, statuses: tuple[str, ...]):
    return func.count(results.c.id).filter(results.c.status.in_(statuses))


def _count_columns(results) -> list:
    passed = _count(results, ("passed",))
    executed = _count(results, EXECUTED)
    pass_rate = func.round(cast(passed, Numeric) / func.nullif(executed, 0), 4)
    return [
        func.count(results.c.id).label("total"),
        passed.label("passed"),
        _count(results, ("failed",)).label("failed"),
        _count(results, ("error",)).label("error"),
        _count(results, ("skipped",)).label("skipped"),
        pass_rate.label("pass_rate"),
    ]


def _percentile(results, fraction: float):
    # percentile_cont ignores NULLs, so skipped results and missing durations drop out.
    executed_duration = case((results.c.status.in_(EXECUTED), results.c.duration_ms))
    value = func.percentile_cont(fraction).within_group(executed_duration)
    return cast(func.round(cast(value, Numeric)), Integer)


def _stats_query(branch: str | None, *conditions) -> Select:
    """One row per matching test case; cases without results in scope get zero counts."""
    results = _scoped_results(branch)
    # In the newest run, report the worst status across its variants.
    severity = case({"error": 0, "failed": 1, "passed": 2}, value=results.c.status, else_=3)
    last_status = array_agg(
        aggregate_order_by(
            results.c.status,
            results.c.run_created_at.desc(),
            results.c.run_id.desc(),
            severity,
        )
    )[1]
    return (
        select(
            TestCase.id.label("test_case_id"),
            TestCase.classname,
            TestCase.name,
            TestCase.file,
            *_count_columns(results),
            _percentile(results, 0.5).label("median_duration_ms"),
            _percentile(results, 0.9).label("p90_duration_ms"),
            last_status.label("last_status"),
            func.max(results.c.run_created_at).label("last_run_at"),
            func.max(results.c.run_created_at)
            .filter(results.c.status.in_(FAILURES))
            .label("last_failed_at"),
        )
        .outerjoin(results, results.c.test_case_id == TestCase.id)
        .where(*conditions)
        .group_by(TestCase.id)
    )


def list_test_stats(
    db: Session,
    repo_id: int,
    *,
    branch: str | None,
    search: str | None,
    sort: SortKey,
    limit: int,
    offset: int,
):
    conditions = [TestCase.repo_id == repo_id]
    if search:
        conditions.append(
            TestCase.name.icontains(search, autoescape=True)
            | TestCase.classname.icontains(search, autoescape=True)
        )
    stats = _stats_query(branch, *conditions).subquery("stats")
    by_name = [stats.c.name, stats.c.classname, stats.c.test_case_id]
    order = {
        "name": by_name,
        "pass_rate": [stats.c.pass_rate.asc().nulls_last(), *by_name],
        "failures": [(stats.c.failed + stats.c.error).desc(), *by_name],
    }[sort]
    query = select(stats).where(stats.c.total > 0).order_by(*order).limit(limit).offset(offset)
    return db.execute(query).mappings().all()


def test_detail(db: Session, test_case_id: int, branch: str | None) -> dict:
    stats = db.execute(_stats_query(branch, TestCase.id == test_case_id)).mappings().one()
    results = _scoped_results(branch)
    variants = db.execute(
        select(results.c.variant, *_count_columns(results))
        .where(results.c.test_case_id == test_case_id)
        .group_by(results.c.variant)
        .order_by(results.c.variant)
    )
    # Runs, not results: each run has one result per variant.
    run_count = db.scalar(
        select(func.count(func.distinct(results.c.run_id))).where(
            results.c.test_case_id == test_case_id
        )
    )
    return {**stats, "run_count": run_count or 0, "by_variant": variants.mappings().all()}


def test_history(
    db: Session, repo: Repository, test_case_id: int, *, branch: str, limit: int, offset: int
) -> list[dict]:
    rows = db.execute(
        select(
            WorkflowRun.id.label("run_id"),
            WorkflowRun.github_run_id,
            WorkflowRun.run_number,
            WorkflowRun.run_attempt,
            WorkflowRun.head_sha,
            WorkflowRun.head_branch,
            WorkflowRun.created_at.label("run_created_at"),
            WorkflowRun.started_at,
            TestResult.variant,
            TestResult.status,
            TestResult.duration_ms,
            TestResult.failure_type,
            func.left(TestResult.failure_message, 500).label("failure_message"),
        )
        .join(WorkflowRun, WorkflowRun.id == TestResult.run_id)
        .where(TestResult.test_case_id == test_case_id, WorkflowRun.head_branch == branch)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc(), TestResult.variant)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return [
        {
            **row,
            "short_sha": row["head_sha"][:7],
            "html_url": html_url(repo, row["github_run_id"], row["run_attempt"]),
        }
        for row in rows
    ]
