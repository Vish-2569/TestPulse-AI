from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app.ai.schema import Category
from app.config import get_settings
from app.db import get_db
from app.models import FailureGroup, Repository
from app.queue import enqueue_analysis
from app.schemas import (
    AIAnalysisOut,
    AnalysisQueuedOut,
    FailureGroupDetailOut,
    FailureGroupOut,
    FailureGroupPageOut,
    FailureGroupStatusIn,
    FailureGroupSummaryOut,
    FailureOccurrencePageOut,
)
from app.services import failure_queries
from app.services.ai_analysis import preferred_analysis

router = APIRouter(tags=["failure-groups"])
Database = Annotated[Session, Depends(get_db)]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def _require_repo(db: Session, repo_id: int) -> None:
    if db.get(Repository, repo_id) is None:
        raise HTTPException(status_code=404, detail="Repository not connected")


def _group_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Failure group not found")


@router.get("/api/failure-groups/{group_id}/analysis", response_model=AIAnalysisOut)
def get_analysis(group_id: int, db: Database):
    preferred = preferred_analysis(db, group_id)
    if preferred is None:
        raise HTTPException(status_code=404, detail="No analysis for this failure group")
    return AIAnalysisOut.model_validate(preferred.row).model_copy(
        update={
            "fallback_reason": preferred.fallback_reason,
            "rules_category": preferred.rules_category,
            "agreement": preferred.agreement,
        }
    )


@router.post(
    "/api/failure-groups/{group_id}/analysis",
    status_code=202,
    response_model=AnalysisQueuedOut,
    responses={404: {"description": "Unknown group"}, 409: {"description": "AI is disabled"}},
)
def request_analysis(group_id: int, db: Database):
    if not get_settings().AI_ENABLED:
        if db.get(FailureGroup, group_id) is None:
            raise _group_not_found()
        raise HTTPException(status_code=409, detail="AI analysis is disabled (AI_ENABLED=false)")
    try:
        job, _ = enqueue_analysis(db, group_id, force=True)
    except NoResultFound:
        raise _group_not_found() from None
    job_id = job.id
    db.commit()
    return {"job_id": job_id}


@router.get("/api/repos/{repo_id}/failure-groups", response_model=FailureGroupPageOut)
def list_failure_groups(
    repo_id: int,
    db: Database,
    status: failure_queries.StatusFilter = "open",
    category: Category | None = None,
    kind: Literal["test", "job"] | None = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Search title and test name")
    ] = None,
    branch: str | None = None,
    cluster_id: int | None = None,
    sort: failure_queries.SortKey = "last_seen",
    page: Page = 1,
    page_size: PageSize = 20,
):
    """Newest activity first by default; every sort is descending."""
    _require_repo(db, repo_id)
    return failure_queries.list_groups(
        db,
        repo_id,
        status=status,
        category=category,
        kind=kind,
        q=q,
        branch=branch,
        cluster_id=cluster_id,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.get("/api/repos/{repo_id}/failure-groups/summary", response_model=FailureGroupSummaryOut)
def failure_group_summary(repo_id: int, db: Database):
    _require_repo(db, repo_id)
    return failure_queries.group_summary(db, repo_id)


@router.get("/api/failure-groups/{group_id}", response_model=FailureGroupDetailOut)
def get_failure_group(group_id: int, db: Database):
    detail = failure_queries.group_detail(db, group_id)
    if detail is None:
        raise _group_not_found()
    return detail


@router.get("/api/failure-groups/{group_id}/occurrences", response_model=FailureOccurrencePageOut)
def list_group_occurrences(group_id: int, db: Database, page: Page = 1, page_size: PageSize = 20):
    if db.get(FailureGroup, group_id) is None:
        raise _group_not_found()
    return failure_queries.list_occurrences(db, group_id, page=page, page_size=page_size)


@router.patch("/api/failure-groups/{group_id}", response_model=FailureGroupOut)
def update_failure_group(group_id: int, body: FailureGroupStatusIn, db: Database):
    if not failure_queries.set_status(db, group_id, body.status):
        raise _group_not_found()
    return failure_queries.get_group(db, group_id)
