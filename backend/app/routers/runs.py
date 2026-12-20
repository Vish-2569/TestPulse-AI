from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import TestCase, TestResult, WorkflowRun
from app.schemas import RunDetailOut, RunFailureOut, RunTestOut
from app.services import failure_queries, run_reports

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, db: Annotated[Session, Depends(get_db)]) -> dict:
    """The list fields plus jobs, per-variant test counts, triaged failures and a verdict."""
    detail = run_reports.run_detail(db, run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return detail


@router.get("/{run_id}/tests", response_model=list[RunTestOut])
def list_run_tests(run_id: int, db: Annotated[Session, Depends(get_db)], status: str | None = None):
    if db.get(WorkflowRun, run_id) is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    query = (
        select(
            TestResult.test_case_id,
            TestCase.classname,
            TestCase.name,
            TestCase.file,
            TestResult.variant,
            TestResult.status,
            TestResult.duration_ms,
            TestResult.failure_type,
            TestResult.failure_message,
        )
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .where(TestResult.run_id == run_id)
        .order_by(TestCase.classname, TestCase.name, TestResult.variant)
    )
    if status is not None:
        query = query.where(TestResult.status == status)
    return db.execute(query).mappings().all()


@router.get("/{run_id}/failures", response_model=list[RunFailureOut])
def list_run_failures(run_id: int, db: Annotated[Session, Depends(get_db)]):
    if db.get(WorkflowRun, run_id) is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return failure_queries.run_failures(db, run_id)
