from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import FlakyScore, Repository, TestCase
from app.schemas import TestDetailOut, TestHistoryOut
from app.services import result_stats
from app.services.flaky import test_evidence
from app.services.flaky_reports import failure_group_for

router = APIRouter(prefix="/api/tests", tags=["tests"])
Database = Annotated[Session, Depends(get_db)]


def _test_case_and_repo(db: Session, test_case_id: int) -> tuple[TestCase, Repository]:
    case = db.get(TestCase, test_case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    return case, db.get(Repository, case.repo_id)


@router.get("/{test_case_id}", response_model=TestDetailOut)
def get_test(test_case_id: int, db: Database, branch: str | None = None):
    """Statistics over `branch` (all branches if omitted); the evidence always uses the
    scorer's window on the default branch."""
    case, repo = _test_case_and_repo(db, test_case_id)
    detail = result_stats.test_detail(db, test_case_id, branch)
    return {
        **detail,
        "full_name": f"{case.classname}::{case.name}" if case.classname else case.name,
        "repo": repo,
        "flaky": db.get(FlakyScore, test_case_id),
        "failure_group_id": db.scalar(select(failure_group_for(test_case_id))),
        "evidence": test_evidence(db, repo, test_case_id),
    }


@router.get("/{test_case_id}/history", response_model=list[TestHistoryOut])
def get_test_history(
    test_case_id: int,
    db: Database,
    branch: Annotated[
        str | None, Query(description="Defaults to the repository's default branch")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Newest first, one item per result (each variant of a run is its own item)."""
    _, repo = _test_case_and_repo(db, test_case_id)
    return result_stats.test_history(
        db, repo, test_case_id, branch=branch or repo.default_branch, limit=limit, offset=offset
    )
