from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app.db import get_db
from app.github_client import GitHubClient, GitHubError, get_github_client
from app.models import Repository
from app.queue import enqueue, enqueue_sync
from app.schemas import (
    BranchOut,
    RepoConnect,
    RepoOut,
    RepoSummaryOut,
    RunPageOut,
    SummaryWindow,
    TestStatsOut,
)
from app.services import result_stats, run_reports
from app.services.repo_summary import repo_summary
from app.services.run_reports import ConclusionFilter

router = APIRouter(prefix="/api/repos", tags=["repositories"])
Database = Annotated[Session, Depends(get_db)]


def _github_session(
    client: Annotated[GitHubClient, Depends(get_github_client)],
) -> Iterator[GitHubClient]:
    try:
        yield client
    finally:
        client.close()


@router.post(
    "",
    response_model=RepoOut,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": RepoOut}},
)
def connect_repo(
    body: RepoConnect,
    response: Response,
    db: Database,
    github: Annotated[GitHubClient, Depends(_github_session)],
) -> RepoOut:
    try:
        remote = github.get_repo(body.owner, body.name)
    except GitHubError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404, detail="Repository not found or the token has no access to it"
            ) from exc
        raise HTTPException(status_code=502, detail=f"GitHub API error: {exc.status_code}") from exc

    fields = {key: remote[key] for key in ("owner", "name", "default_branch")}
    # Let the unique constraint arbitrate simultaneous connects to the same repository.
    with db.begin():
        repo = db.scalar(
            insert(Repository)
            .values(github_id=remote["id"], **fields)
            .on_conflict_do_nothing(index_elements=[Repository.github_id])
            .returning(Repository)
        )
        if repo is None:
            repo = db.scalars(
                update(Repository)
                .where(Repository.github_id == remote["id"])
                .values(**fields)
                .returning(Repository)
            ).one()
            response.status_code = status.HTTP_200_OK
        else:
            enqueue(db, "sync_repo", {"repo_id": repo.id}, commit=False)
        return RepoOut.model_validate(repo)


@router.get("", response_model=list[RepoOut])
def list_repos(db: Database):
    return db.scalars(select(Repository).order_by(Repository.id)).all()


def _get_repo_or_404(db: Session, repo_id: int) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not connected")
    return repo


@router.get("/{repo_id}", response_model=RepoOut)
def get_repo(repo_id: int, db: Database) -> Repository:
    return _get_repo_or_404(db, repo_id)


@router.get("/{repo_id}/summary", response_model=RepoSummaryOut)
def get_repo_summary(
    repo_id: int, db: Database, days: SummaryWindow = SummaryWindow.fortnight
) -> dict:
    """KPIs, a daily trend and top lists for the overview page; see app.services.repo_summary."""
    return repo_summary(db, _get_repo_or_404(db, repo_id), int(days))


@router.delete("/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repo(repo_id: int, db: Database) -> None:
    db.delete(_get_repo_or_404(db, repo_id))
    db.commit()


@router.post("/{repo_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_repo(repo_id: int, db: Database) -> dict[str, int | str]:
    with db.begin():
        try:
            job, _ = enqueue_sync(db, repo_id)
        except NoResultFound as exc:
            raise HTTPException(status_code=404, detail="Repository not connected") from exc
        return {"job_id": job.id, "status": job.status}


@router.get("/{repo_id}/runs", response_model=RunPageOut)
def list_runs(
    repo_id: int,
    db: Database,
    branch: str | None = None,
    conclusion: ConclusionFilter = "all",
    event: str | None = None,
    status: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    """Newest first, with test counts and triage counts per run."""
    repo = _get_repo_or_404(db, repo_id)
    return run_reports.list_runs(
        db,
        repo,
        branch=branch,
        conclusion=conclusion,
        event=event,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.get("/{repo_id}/branches", response_model=list[BranchOut])
def list_branches(repo_id: int, db: Database) -> list[dict]:
    """Branches that have runs, with run counts; the default branch comes first."""
    return run_reports.list_branches(db, _get_repo_or_404(db, repo_id))


@router.get("/{repo_id}/tests", response_model=list[TestStatsOut])
def list_repo_tests(
    repo_id: int,
    db: Database,
    branch: str | None = None,
    search: str | None = None,
    sort: Literal["name", "pass_rate", "failures"] = "name",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    _get_repo_or_404(db, repo_id)
    return result_stats.list_test_stats(
        db, repo_id, branch=branch, search=search, sort=sort, limit=limit, offset=offset
    )
