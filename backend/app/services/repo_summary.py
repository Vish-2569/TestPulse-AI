"""Repository overview: KPIs, a daily trend and short lists, in a fixed number of queries.

Window: the last `days` UTC calendar days including today, on the database clock, so the
trend always has exactly `days` entries. Run metrics use the default branch; failure-group
metrics use every branch (a group is shared by all branches).
"""

from datetime import timedelta

from sqlalchemy import Integer, case, cast, func, literal, select, text
from sqlalchemy.orm import Session

from app.models import (
    Failure,
    FailureGroup,
    FlakyScore,
    IngestJob,
    Repository,
    TestCase,
    WorkflowRun,
)
from app.services.ai_analysis import analysis_badges
from app.services.group_titles import with_display_titles

TOP_LIMIT = 5

_TREND = text(
    """
    SELECT d.day::date AS date,
           count(r.id) FILTER (WHERE r.conclusion = 'success') AS passed,
           count(r.id) FILTER (WHERE r.conclusion = 'failure') AS failed
    FROM generate_series(
             date_trunc('day', now() AT TIME ZONE 'UTC') - make_interval(days => :days - 1),
             date_trunc('day', now() AT TIME ZONE 'UTC'),
             interval '1 day'
         ) AS d(day)
    LEFT JOIN workflow_runs AS r
           ON r.repo_id = :repo_id
          AND r.head_branch = :branch
          AND r.status = 'completed'
          AND date_trunc('day', r.created_at AT TIME ZONE 'UTC') = d.day
    GROUP BY d.day
    ORDER BY d.day
    """
)


def window_start(days: int):
    """UTC midnight `days - 1` days ago, as a timestamptz expression on the database clock."""
    today = func.date_trunc("day", func.timezone("UTC", func.now()))
    return func.timezone("UTC", today - literal(timedelta(days=days - 1)))


def html_url(repo: Repository, github_run_id: int, attempt: int) -> str:
    url = f"https://github.com/{repo.owner}/{repo.name}/actions/runs/{github_run_id}"
    return f"{url}/attempts/{attempt}" if attempt > 1 else url


def _run_stats(db: Session, repo: Repository, start) -> dict:
    run = WorkflowRun
    completed = run.status == "completed"
    row = db.execute(
        select(
            start.label("window_start"),
            func.count().filter(completed, run.conclusion == "success").label("succeeded"),
            func.count().filter(completed, run.conclusion == "failure").label("failed"),
            # percentile_cont ignores NULLs, so only completed runs with a duration count.
            func.percentile_cont(0.5)
            .within_group(case((completed, run.duration_s)))
            .label("median_duration"),
        ).where(
            run.repo_id == repo.id,
            run.head_branch == repo.default_branch,
            run.created_at >= start,
        )
    ).one()
    decided = row.succeeded + row.failed
    return {
        "window_start": row.window_start,
        "runs_succeeded": row.succeeded,
        "runs_failed": row.failed,
        "run_success_rate": row.succeeded / decided if decided else None,
        "median_run_duration_seconds": row.median_duration,
    }


def _group_stats(db: Session, repo_id: int, start) -> dict:
    badges = analysis_badges()
    groups = badges.join(
        select(FailureGroup.status, FailureGroup.first_seen_at, *badges.columns()).where(
            FailureGroup.repo_id == repo_id
        ),
        FailureGroup.id,
    ).subquery()
    is_open = groups.c.status == "open"
    compared = groups.c.agreement.is_not(None)
    row = db.execute(
        select(
            func.count().filter(is_open).label("open"),
            func.count().filter(is_open, groups.c.first_seen_at >= start).label("new"),
            func.count().filter(groups.c.category_source == "ai").label("with_ai"),
            func.count().filter(compared).label("compared"),
            func.avg(cast(groups.c.agreement, Integer)).filter(compared).label("agreement"),
        )
    ).one()
    return {
        "open_failure_groups": row.open,
        "new_failure_groups": row.new,
        "ai": {
            "groups_with_analysis": row.with_ai,
            "groups_compared": row.compared,
            "agreement_rate": float(row.agreement) if row.agreement is not None else None,
        },
    }


def _flaky_counts(db: Session, repo_id: int) -> dict:
    row = db.execute(
        select(
            func.count().filter(FlakyScore.state == "flaky").label("flaky"),
            func.count().filter(FlakyScore.state == "failing").label("failing"),
        )
        .join(TestCase, TestCase.id == FlakyScore.test_case_id)
        .where(TestCase.repo_id == repo_id)
    ).one()
    return {"flaky_tests": row.flaky, "failing_tests": row.failing}


def _last_synced(db: Session, repo_id: int):
    return db.scalar(
        select(func.max(IngestJob.finished_at)).where(
            IngestJob.type == "sync_repo",
            IngestJob.status == "done",
            IngestJob.payload.contains({"repo_id": repo_id}),
        )
    )


def _top_failure_groups(db: Session, repo_id: int, start) -> list[dict]:
    badges = analysis_badges()
    occurrences = (
        select(Failure.group_id, func.count().label("occurrences"))
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(WorkflowRun.created_at >= start)
        .group_by(Failure.group_id)
        .subquery()
    )
    query = select(
        FailureGroup.id,
        FailureGroup.title,
        FailureGroup.kind,
        occurrences.c.occurrences,
        FailureGroup.last_seen_at.label("last_seen"),
        *badges.columns(),
    ).join(occurrences, occurrences.c.group_id == FailureGroup.id)
    query = badges.join(query, FailureGroup.id).where(
        FailureGroup.repo_id == repo_id, FailureGroup.status == "open"
    )
    rows = db.execute(
        query.order_by(
            occurrences.c.occurrences.desc(),
            FailureGroup.last_seen_at.desc().nulls_last(),
            FailureGroup.id,
        ).limit(TOP_LIMIT)
    ).mappings()
    fields = (
        "id",
        "title",
        "kind",
        "occurrences",
        "last_seen",
        "category",
        "category_source",
        "agreement",
    )
    return with_display_titles(db, [{key: row[key] for key in fields} for row in rows])


def _top_flaky_tests(db: Session, repo_id: int) -> list[dict]:
    name = case(
        (TestCase.classname == "", TestCase.name),
        else_=TestCase.classname + "::" + TestCase.name,
    )
    rows = db.execute(
        select(
            TestCase.id.label("test_case_id"),
            name.label("name"),
            FlakyScore.score,
            FlakyScore.state,
            FlakyScore.runs_considered.label("runs"),
            FlakyScore.failures,
        )
        .join(TestCase, TestCase.id == FlakyScore.test_case_id)
        .where(TestCase.repo_id == repo_id, FlakyScore.state == "flaky")
        .order_by(FlakyScore.score.desc(), TestCase.id)
        .limit(TOP_LIMIT)
    ).mappings()
    return [dict(row) for row in rows]


def _latest_runs(db: Session, repo: Repository) -> list[dict]:
    runs = db.scalars(
        select(WorkflowRun)
        .where(WorkflowRun.repo_id == repo.id)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
        .limit(TOP_LIMIT)
    )
    return [
        {
            "id": run.id,
            "github_run_id": run.github_run_id,
            "run_attempt": run.run_attempt,
            "workflow_name": run.workflow_name,
            "branch": run.head_branch,
            "status": run.status,
            "conclusion": run.conclusion,
            "created_at": run.created_at,
            "started_at": run.started_at,
            "duration_seconds": run.duration_s,
            "html_url": html_url(repo, run.github_run_id, run.run_attempt),
        }
        for run in runs
    ]


def repo_summary(db: Session, repo: Repository, days: int) -> dict:
    start = window_start(days)
    trend = db.execute(
        _TREND, {"days": days, "repo_id": repo.id, "branch": repo.default_branch}
    ).mappings()
    return {
        "repo_id": repo.id,
        "days": days,
        "default_branch": repo.default_branch,
        **_run_stats(db, repo, start),
        **_group_stats(db, repo.id, start),
        **_flaky_counts(db, repo.id),
        "last_synced_at": _last_synced(db, repo.id),
        "trend": [dict(row) for row in trend],
        "top_failure_groups": _top_failure_groups(db, repo.id, start),
        "top_flaky_tests": _top_flaky_tests(db, repo.id),
        "latest_runs": _latest_runs(db, repo),
    }
