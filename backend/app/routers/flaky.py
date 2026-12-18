from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Repository
from app.queue import enqueue_unique
from app.schemas import FlakySummaryOut, FlakyTestOut
from app.services import flaky_reports

router = APIRouter(prefix="/api/repos/{repo_id}/flaky", tags=["flaky"])
Database = Annotated[Session, Depends(get_db)]


def _connected_repo(repo_id: int, db: Database) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not connected")
    return repo


ConnectedRepo = Annotated[Repository, Depends(_connected_repo)]


@router.get("", response_model=list[FlakyTestOut])
def list_flaky(
    repo: ConnectedRepo,
    db: Database,
    state: flaky_reports.StateFilter = "flaky",
    include_absent: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return flaky_reports.list_flaky_tests(
        db, repo.id, state=state, include_absent=include_absent, limit=limit, offset=offset
    )


@router.get("/summary", response_model=FlakySummaryOut)
def get_flaky_summary(repo: ConnectedRepo, db: Database):
    return flaky_reports.flaky_summary(db, repo)


@router.post("/recompute", status_code=status.HTTP_202_ACCEPTED)
def recompute_flaky(repo_id: int, db: Database) -> dict[str, int | str]:
    with db.begin():
        # Lock the repository so concurrent requests share one active scoring job.
        locked = db.scalar(select(Repository.id).where(Repository.id == repo_id).with_for_update())
        if locked is None:
            raise HTTPException(status_code=404, detail="Repository not connected")
        job, _ = enqueue_unique(db, "score_flaky", "repo_id", repo_id)
        return {"job_id": job.id, "status": job.status}
