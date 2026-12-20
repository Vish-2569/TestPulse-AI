from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import BigInteger, func, or_, select, update, values
from sqlalchemy import column as sql_column
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.github_client import GitHubClient, GitHubError, RateLimitLow, check_rate_limit
from app.models import Job, Repository, WorkflowRun


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _pages(gh: GitHubClient, repo: Repository, max_runs: int) -> Iterator[list[dict]]:
    per_page = min(100, max_runs)
    count = 0
    page = 1
    while count < max_runs:
        check_rate_limit(gh)
        result = gh.list_workflow_runs(repo.owner, repo.name, per_page=per_page, page=page)
        runs = result["runs"][: max_runs - count]
        if not runs:
            break
        yield runs
        count += len(runs)
        if count >= result["total_count"]:
            break
        page += 1


def _completed_with_jobs(db: Session, repo_id: int, runs: list[dict]) -> set[tuple]:
    # One lookup per page, not a separate SELECT for every run and its jobs.
    query = select(
        WorkflowRun.github_run_id, WorkflowRun.run_attempt, WorkflowRun.github_updated_at
    ).where(
        WorkflowRun.repo_id == repo_id,
        WorkflowRun.github_run_id.in_([run["id"] for run in runs]),
        WorkflowRun.status == "completed",
        WorkflowRun.github_updated_at.is_not(None),
        WorkflowRun.jobs.any(),
    )
    return {tuple(row) for row in db.execute(query)}


def _upsert_run(db: Session, repo_id: int, run: dict) -> tuple[int, bool]:
    started = _timestamp(run.get("run_started_at"))
    updated = _timestamp(run.get("updated_at"))
    completed = updated if run["status"] == "completed" else None
    fields = {
        "github_updated_at": updated,
        "workflow_name": run.get("workflow_name") or run.get("name") or "",
        "head_sha": run["head_sha"],
        "head_branch": run.get("head_branch"),
        "event": run["event"],
        "status": run["status"],
        "conclusion": run.get("conclusion"),
        "run_number": run.get("run_number"),
        "created_at": _timestamp(run["created_at"]),
        "started_at": started,
        "completed_at": completed,
        "duration_s": int((completed - started).total_seconds()) if started and completed else None,
    }
    attempt = run.get("run_attempt") or 1
    # RETURNING gives a new ID only on insert, so counts don't depend on a prior SELECT.
    run_id = db.scalar(
        insert(WorkflowRun)
        .values(repo_id=repo_id, github_run_id=run["id"], run_attempt=attempt, **fields)
        .on_conflict_do_nothing(index_elements=[WorkflowRun.github_run_id, WorkflowRun.run_attempt])
        .returning(WorkflowRun.id)
    )
    if run_id is not None:
        return run_id, True
    # A payload without a backfill field must not erase a value stored earlier.
    changes = {
        key: value
        for key, value in fields.items()
        if not (key in BACKFILL_FIELDS and value is None)
    }
    run_id = db.scalars(
        update(WorkflowRun)
        .where(WorkflowRun.github_run_id == run["id"], WorkflowRun.run_attempt == attempt)
        .values(**changes)
        .returning(WorkflowRun.id)
    ).one()
    return run_id, False


# Columns added after runs were first stored. Unchanged runs are skipped by incremental sync,
# so these are filled separately wherever they are still NULL, and never overwritten with NULL.
BACKFILL_FIELDS = ("run_number",)


def _backfill_columns():
    return [WorkflowRun.__table__.c[name] for name in BACKFILL_FIELDS]


def missing_field_count(db: Session, repo_id: int) -> int:
    """Stored runs of the repository with at least one BACKFILL_FIELDS column still NULL."""
    missing = or_(*(column.is_(None) for column in _backfill_columns()))
    return db.scalar(select(func.count()).where(WorkflowRun.repo_id == repo_id, missing))


def fill_missing_fields(
    db: Session, repo_id: int, runs: list[dict], *, dry_run: bool = False
) -> int:
    """Fill NULL BACKFILL_FIELDS from one page of the GitHub runs list; returns rows changed.

    One statement per page. Matches on github_run_id only: GitHub lists a run's latest
    attempt, and these fields are the same for every attempt. Existing values are kept.
    """
    columns = _backfill_columns()
    rows = [
        (run["id"], *(run.get(column.name) for column in columns))
        for run in runs
        if any(run.get(column.name) is not None for column in columns)
    ]
    if not rows:
        return 0
    page = values(
        sql_column("github_run_id", BigInteger()),
        *(sql_column(column.name, column.type) for column in columns),
        name="page",
    ).data(rows)
    target = (
        WorkflowRun.repo_id == repo_id,
        WorkflowRun.github_run_id == page.c.github_run_id,
        or_(*(column.is_(None) for column in columns)),
        or_(*(page.c[column.name].is_not(None) for column in columns)),
    )
    if dry_run:
        return db.scalar(select(func.count()).select_from(WorkflowRun).where(*target))
    statement = (
        update(WorkflowRun)
        .where(*target)
        .values({column.name: func.coalesce(column, page.c[column.name]) for column in columns})
        .execution_options(synchronize_session=False)
    )
    return db.execute(statement).rowcount


def _upsert_jobs(db: Session, run_id: int, jobs: list[dict]) -> None:
    if not jobs:
        return
    rows = []
    for job in jobs:
        failed_step = next(
            (step["name"] for step in job.get("steps", []) if step.get("conclusion") == "failure"),
            None,
        )
        rows.append(
            {
                "run_id": run_id,
                "github_job_id": job["id"],
                "name": job["name"],
                "status": job["status"],
                "conclusion": job.get("conclusion"),
                "started_at": _timestamp(job.get("started_at")),
                "completed_at": _timestamp(job.get("completed_at")),
                "failed_step": failed_step,
            }
        )
    statement = insert(Job).values(rows)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[Job.github_job_id],
            set_={key: statement.excluded[key] for key in rows[0] if key != "github_job_id"},
        )
    )


def backfill_repo(
    db: Session, gh: GitHubClient, repo: Repository, max_runs: int = 100
) -> dict[str, int]:
    initial_calls = gh.request_count
    summary = {"runs_inserted": 0, "runs_updated": 0, "jobs_upserted": 0, "runs_skipped": 0}
    try:
        # Rows still missing a newer field; while any remain, unchanged pages don't end the sync.
        missing = missing_field_count(db, repo.id)
        for runs in _pages(gh, repo, max_runs):
            if missing:
                missing -= fill_missing_fields(db, repo.id, runs)
            stored = _completed_with_jobs(db, repo.id, runs)
            skipped = 0
            for run in runs:
                key = (run["id"], run.get("run_attempt") or 1, _timestamp(run.get("updated_at")))
                if run["status"] == "completed" and key in stored:
                    skipped += 1
                    continue
                run_id, inserted = _upsert_run(db, repo.id, run)
                summary["runs_inserted" if inserted else "runs_updated"] += 1
                if run["status"] == "completed":
                    check_rate_limit(gh)
                    jobs = gh.list_run_jobs(repo.owner, repo.name, run["id"])
                    _upsert_jobs(db, run_id, jobs)
                    summary["jobs_upserted"] += len(jobs)
            summary["runs_skipped"] += skipped
            if skipped == len(runs) and missing <= 0:
                break
        db.commit()
    except Exception as exc:
        db.rollback()
        if (
            isinstance(exc, GitHubError)
            and exc.status_code in (403, 429)
            and gh.rate_limit_remaining == 0
        ):
            raise RateLimitLow.from_epoch(gh.rate_limit_reset) from exc
        raise
    summary["api_calls"] = gh.request_count - initial_calls
    return summary


def backfill_missing_fields(
    db: Session, gh: GitHubClient, repo: Repository, *, per_page: int = 100, dry_run: bool = False
) -> dict[str, int]:
    """Fill NULL BACKFILL_FIELDS for every stored run of a repository from the GitHub runs list.

    Read-only towards GitHub (runs list only) and stops as early as possible: no request when
    nothing is missing, and no further pages once every gap is found or a page reaches runs
    older than the oldest gap (the list is newest first).
    """
    missing_columns = or_(*(column.is_(None) for column in _backfill_columns()))
    gaps = db.execute(
        select(WorkflowRun.github_run_id, WorkflowRun.created_at).where(
            WorkflowRun.repo_id == repo.id, missing_columns
        )
    ).all()
    report = {"missing": len(gaps), "updated": 0, "api_calls": 0, "remaining": len(gaps)}
    if not gaps:
        return report
    pending = {run_id for run_id, _ in gaps}
    oldest = min(created for _, created in gaps)
    initial_calls = gh.request_count
    page, seen = 1, 0
    try:
        while pending:
            check_rate_limit(gh)
            result = gh.list_workflow_runs(repo.owner, repo.name, per_page=per_page, page=page)
            runs = result["runs"]
            if not runs:
                break
            report["updated"] += fill_missing_fields(db, repo.id, runs, dry_run=dry_run)
            pending -= {run["id"] for run in runs}
            seen += len(runs)
            page_oldest = min(_timestamp(run["created_at"]) for run in runs)
            if seen >= result["total_count"] or page_oldest < oldest:
                break
            page += 1
    finally:
        report["api_calls"] = gh.request_count - initial_calls
        if dry_run:
            db.rollback()
        else:
            db.commit()
    report["remaining"] = report["missing"] - report["updated"]
    return report
