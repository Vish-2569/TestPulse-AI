"""Read-only queries over stored flaky scores; scoring itself lives in flaky.py."""

from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FlakyScore, Repository, TestCase

STATES = ("flaky", "failing", "stable", "insufficient_data")
StateFilter = Literal["flaky", "failing", "stable", "insufficient_data", "all"]


def list_flaky_tests(
    db: Session,
    repo_id: int,
    *,
    state: StateFilter,
    include_absent: bool,
    limit: int,
    offset: int,
):
    query = (
        select(*FlakyScore.__table__.columns, TestCase.classname, TestCase.name, TestCase.file)
        .join(TestCase, TestCase.id == FlakyScore.test_case_id)
        .where(TestCase.repo_id == repo_id)
    )
    if state != "all":
        query = query.where(FlakyScore.state == state)
    if not include_absent:
        query = query.where(FlakyScore.runs_considered > 0)
    query = (
        query.order_by(
            FlakyScore.score.desc(),
            FlakyScore.failures.desc(),
            TestCase.name,
            TestCase.classname,
            TestCase.id,
        )
        .limit(limit)
        .offset(offset)
    )
    return db.execute(query).mappings().all()


def flaky_summary(db: Session, repo: Repository) -> dict:
    """Counts are disjoint: tests absent from the default branch are counted only once."""
    present = FlakyScore.runs_considered > 0
    row = (
        db.execute(
            select(
                *(
                    func.count().filter(present, FlakyScore.state == state).label(state)
                    for state in STATES
                ),
                func.count()
                .filter(FlakyScore.runs_considered == 0)
                .label("absent_from_default_branch"),
                func.max(FlakyScore.computed_at).label("computed_at"),
            )
            .select_from(FlakyScore)
            .join(TestCase, TestCase.id == FlakyScore.test_case_id)
            .where(TestCase.repo_id == repo.id)
        )
        .mappings()
        .one()
    )
    return {**row, "default_branch": repo.default_branch}
