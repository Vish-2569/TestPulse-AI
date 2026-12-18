from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.github_client import GitHubClient
from app.models import Job, Repository, WorkflowRun


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _runs(gh: GitHubClient, repo: Repository, max_runs: int) -> Iterator[dict]:
    per_page = min(100, max_runs)
    count = 0
    page = 1
    while count < max_runs:
        result = gh.list_workflow_runs(repo.owner, repo.name, per_page=per_page, page=page)
        if not result["runs"]:
            break
        for run in result["runs"][: max_runs - count]:
            yield run
            count += 1
        if count >= result["total_count"]:
            break
        page += 1


def _upsert_run(db: Session, repo_id: int, run: dict) -> tuple[int, bool]:
    started = _timestamp(run.get("run_started_at"))
    completed = _timestamp(run.get("updated_at")) if run["status"] == "completed" else None
    fields = {
        "workflow_name": run.get("workflow_name") or run.get("name") or "",
        "head_sha": run["head_sha"],
        "head_branch": run.get("head_branch"),
        "event": run["event"],
        "status": run["status"],
        "conclusion": run.get("conclusion"),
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
    run_id = db.scalars(
        update(WorkflowRun)
        .where(WorkflowRun.github_run_id == run["id"], WorkflowRun.run_attempt == attempt)
        .values(**fields)
        .returning(WorkflowRun.id)
    ).one()
    return run_id, False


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
    summary = {"runs_inserted": 0, "runs_updated": 0, "jobs_upserted": 0}
    try:
        for run in _runs(gh, repo, max_runs):
            run_id, inserted = _upsert_run(db, repo.id, run)
            summary["runs_inserted" if inserted else "runs_updated"] += 1
            if run["status"] == "completed":
                jobs = gh.list_run_jobs(repo.owner, repo.name, run["id"])
                _upsert_jobs(db, run_id, jobs)
                summary["jobs_upserted"] += len(jobs)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return summary
