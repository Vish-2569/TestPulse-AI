from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import WorkflowRun
from app.schemas import RunDetailOut

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, db: Annotated[Session, Depends(get_db)]) -> WorkflowRun:
    run = db.get(WorkflowRun, run_id, options=[selectinload(WorkflowRun.jobs)])
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return run
