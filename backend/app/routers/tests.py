from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import FlakyScore, TestCase
from app.schemas import TestDetailOut, TestHistoryOut
from app.services import result_stats

router = APIRouter(prefix="/api/tests", tags=["tests"])
Database = Annotated[Session, Depends(get_db)]


def _require_test_case(db: Session, test_case_id: int) -> None:
    if db.get(TestCase, test_case_id) is None:
        raise HTTPException(status_code=404, detail="Test case not found")


@router.get("/{test_case_id}", response_model=TestDetailOut)
def get_test(test_case_id: int, db: Database, branch: str | None = None):
    _require_test_case(db, test_case_id)
    detail = result_stats.test_detail(db, test_case_id, branch)
    return {**detail, "flaky": db.get(FlakyScore, test_case_id)}


@router.get("/{test_case_id}/history", response_model=list[TestHistoryOut])
def get_test_history(
    test_case_id: int,
    db: Database,
    branch: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    _require_test_case(db, test_case_id)
    return result_stats.test_history(db, test_case_id, branch=branch, limit=limit, offset=offset)
