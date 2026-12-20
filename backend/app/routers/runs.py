from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import TestCase, TestResult, WorkflowRun
from app.schemas import RunDetailOut, RunFailureOut, RunOut, RunTestOut, RunTestsSummary
from app.services import failure_queries

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, db: Annotated[Session, Depends(get_db)]) -> RunDetailOut:
    run = db.get(WorkflowRun, run_id, options=[selectinload(WorkflowRun.jobs)])
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    counts = dict(
        db.execute(
            select(TestResult.status, func.count())
            .where(TestResult.run_id == run_id)
            .group_by(TestResult.status)
        ).all()
    )
    return RunDetailOut(
        **RunOut.model_validate(run).model_dump(),
        jobs=run.jobs,
        tests=RunTestsSummary(total=sum(counts.values()), **counts),
    )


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
