"""Read-only queries over stored flaky scores; scoring itself lives in flaky.py."""

from typing import Literal

from sqlalchemy import Float, Numeric, case, cast, func, select
from sqlalchemy.orm import Session

from app.models import FailureGroup, FlakyScore, Repository, TestCase, TestResult, WorkflowRun
from app.services.flaky import FAILURE_STATUSES

STATES = ("flaky", "failing", "stable", "insufficient_data")
StateFilter = Literal["flaky", "failing", "stable", "insufficient_data", "all"]
SortKey = Literal["score", "failure_rate", "last_failure"]


def display_name():
    """ "classname::name", or just the name for collection errors (empty classname)."""
    return case(
        (TestCase.classname == "", TestCase.name), else_=TestCase.classname + "::" + TestCase.name
    )


def failure_group_for(test_case_id):
    """The test's failure group, if any: an open one first, then the most recently seen."""
    return (
        select(FailureGroup.id)
        .where(FailureGroup.test_case_id == test_case_id)
        .order_by(
            case((FailureGroup.status == "open", 0), else_=1),
            FailureGroup.last_seen_at.desc().nulls_last(),
            FailureGroup.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )


def list_flaky_tests(
    db: Session,
    repo: Repository,
    *,
    state: StateFilter,
    q: str | None,
    sort: SortKey,
    include_absent: bool,
    page: int,
    page_size: int,
) -> dict:
    """Stored scores with their default-branch failure history, one page plus the total."""
    last_failure = (
        select(TestResult.test_case_id, func.max(WorkflowRun.created_at).label("last_failure_at"))
        .join(WorkflowRun, WorkflowRun.id == TestResult.run_id)
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .where(
            TestCase.repo_id == repo.id,
            WorkflowRun.head_branch == repo.default_branch,
            TestResult.status.in_(sorted(FAILURE_STATUSES)),
        )
        .group_by(TestResult.test_case_id)
        .subquery("last_failure")
    )
    failure_rate = case(
        (
            FlakyScore.runs_considered > 0,
            FlakyScore.failures / cast(FlakyScore.runs_considered, Float),
        ),
        else_=None,
    )
    query = (
        select(
            TestCase.id.label("test_id"),
            display_name().label("name"),
            TestCase.classname,
            TestCase.file,
            FlakyScore.state,
            FlakyScore.score,
            FlakyScore.runs_considered.label("runs"),
            FlakyScore.failures,
            func.round(cast(failure_rate, Numeric), 4).label("failure_rate"),
            FlakyScore.flips,
            FlakyScore.flip_rate,
            last_failure.c.last_failure_at,
            failure_group_for(TestCase.id).label("failure_group_id"),
            FlakyScore.computed_at.label("scored_at"),
        )
        .join(TestCase, TestCase.id == FlakyScore.test_case_id)
        .outerjoin(last_failure, last_failure.c.test_case_id == TestCase.id)
        .where(TestCase.repo_id == repo.id)
    )
    if state != "all":
        query = query.where(FlakyScore.state == state)
    if not include_absent:
        query = query.where(FlakyScore.runs_considered > 0)
    if q and q.strip():
        query = query.where(display_name().icontains(q.strip(), autoescape=True))
    by_name = [TestCase.name, TestCase.classname, TestCase.id]
    order = {
        "score": [FlakyScore.score.desc(), FlakyScore.failures.desc(), *by_name],
        "failure_rate": [failure_rate.desc().nulls_last(), FlakyScore.score.desc(), *by_name],
        "last_failure": [last_failure.c.last_failure_at.desc().nulls_last(), *by_name],
    }[sort]
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(*order).limit(page_size).offset((page - 1) * page_size))
    return {"items": rows.mappings().all(), "total": total, "page": page, "page_size": page_size}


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
