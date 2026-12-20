"""Read and update queries for failure groups. Lists use aggregated SQL, never per-group queries."""

from datetime import timedelta
from typing import Literal

from sqlalchemy import Select, case, func, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlalchemy.orm import Session

from app.models import Failure, FailureGroup, FlakyScore, TestCase, WorkflowRun
from app.services.ai_analysis import analysis_badges

StatusFilter = Literal["open", "resolved", "all"]
SortKey = Literal["occurrences", "recent"]
NEW_WINDOW = timedelta(hours=24)
EXCERPT_LIMIT = 2000

# "classname::name", just the name for collection errors (empty classname), None for jobs.
TEST_NAME = case(
    (TestCase.id.is_(None), None),
    (TestCase.classname == "", TestCase.name),
    else_=TestCase.classname + "::" + TestCase.name,
)
IS_NEW = func.coalesce(FailureGroup.first_seen_at >= func.now() - NEW_WINDOW, False)


def _occurrence_stats(branch: str | None):
    """Per group: sorted distinct branches of all occurrences and the count on `branch`."""
    branch_column = WorkflowRun.head_branch
    counted = func.count(Failure.id)
    if branch is not None:
        counted = counted.filter(branch_column == branch)
    return (
        select(
            Failure.group_id.label("group_id"),
            array_agg(aggregate_order_by(branch_column.distinct(), branch_column))
            .filter(branch_column.is_not(None))
            .label("branches"),
            counted.label("branch_count"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .group_by(Failure.group_id)
        .subquery("occurrence_stats")
    )


def _groups_query(branch: str | None = None) -> tuple[Select, object]:
    stats = _occurrence_stats(branch)
    badges = analysis_badges()
    occurrences = stats.c.branch_count if branch is not None else FailureGroup.occurrence_count
    query = (
        select(
            FailureGroup.id,
            FailureGroup.kind,
            FailureGroup.title,
            FailureGroup.test_case_id,
            TEST_NAME.label("test_name"),
            FailureGroup.status,
            func.coalesce(occurrences, 0).label("occurrence_count"),
            FailureGroup.first_seen_at,
            FailureGroup.last_seen_at,
            FailureGroup.last_run_id,
            FailureGroup.cluster_id,
            FailureGroup.reopened_count,
            func.coalesce(stats.c.branches, []).label("branches"),
            IS_NEW.label("is_new"),
            badges.c.ai_status,
            badges.c.ai_category,
        )
        .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
        .outerjoin(stats, stats.c.group_id == FailureGroup.id)
        .outerjoin(badges, badges.c.failure_group_id == FailureGroup.id)
    )
    if branch is not None:
        query = query.where(stats.c.branch_count > 0)
    return query, occurrences


def list_groups(
    db: Session,
    repo_id: int,
    *,
    status: StatusFilter,
    kind: str | None,
    branch: str | None,
    cluster_id: int | None,
    sort: SortKey,
    limit: int,
    offset: int,
):
    query, occurrences = _groups_query(branch)
    query = query.where(FailureGroup.repo_id == repo_id)
    if status != "all":
        query = query.where(FailureGroup.status == status)
    if kind is not None:
        query = query.where(FailureGroup.kind == kind)
    if cluster_id is not None:
        query = query.where(FailureGroup.cluster_id == cluster_id)
    if sort == "recent":
        order = [FailureGroup.last_seen_at.desc().nulls_last(), FailureGroup.id.desc()]
    else:
        order = [
            func.coalesce(occurrences, 0).desc(),
            FailureGroup.last_seen_at.desc().nulls_last(),
            FailureGroup.id,
        ]
    return db.execute(query.order_by(*order).limit(limit).offset(offset)).mappings().all()


def group_summary(db: Session, repo_id: int) -> dict:
    is_open = FailureGroup.status == "open"
    row = (
        db.execute(
            select(
                func.count().filter(is_open).label("open"),
                func.count().filter(FailureGroup.status == "resolved").label("resolved"),
                func.count()
                .filter(FailureGroup.first_seen_at >= func.now() - NEW_WINDOW)
                .label("new_last_24h"),
                func.count().filter(FailureGroup.reopened_count > 0).label("regressed"),
                func.count(FailureGroup.cluster_id.distinct()).filter(is_open).label("clusters"),
            ).where(FailureGroup.repo_id == repo_id)
        )
        .mappings()
        .one()
    )
    return dict(row)


def get_group(db: Session, group_id: int):
    query, _ = _groups_query()
    return db.execute(query.where(FailureGroup.id == group_id)).mappings().one_or_none()


def group_detail(db: Session, group_id: int) -> dict | None:
    group = get_group(db, group_id)
    if group is None:
        return None
    stored = db.get(FailureGroup, group_id)
    latest_excerpt = db.scalar(
        select(Failure.excerpt)
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id == group_id)
        .order_by(WorkflowRun.created_at.desc(), Failure.id.desc())
        .limit(1)
    )
    flaky = None
    if stored.test_case_id is not None:
        score = db.get(FlakyScore, stored.test_case_id)
        if score is not None:
            flaky = {"state": score.state, "score": score.score, "reasons": score.reasons}
    related = []
    if stored.cluster_id is not None:
        related = (
            db.execute(
                select(
                    FailureGroup.id,
                    FailureGroup.title,
                    TEST_NAME.label("test_name"),
                    FailureGroup.occurrence_count,
                )
                .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
                .where(FailureGroup.cluster_id == stored.cluster_id, FailureGroup.id != group_id)
                .order_by(FailureGroup.occurrence_count.desc(), FailureGroup.id)
            )
            .mappings()
            .all()
        )
    return {
        **group,
        "signature": stored.signature,
        "latest_excerpt": latest_excerpt,
        "flaky": flaky,
        "related_groups": related,
    }


def list_occurrences(db: Session, group_id: int, *, limit: int, offset: int):
    return (
        db.execute(
            select(
                Failure.id.label("failure_id"),
                WorkflowRun.id.label("run_id"),
                WorkflowRun.github_run_id,
                WorkflowRun.head_branch,
                WorkflowRun.head_sha,
                WorkflowRun.created_at.label("run_created_at"),
                Failure.variant,
                Failure.source,
                func.left(Failure.excerpt, EXCERPT_LIMIT).label("excerpt"),
            )
            .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
            .where(Failure.group_id == group_id)
            .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc(), Failure.id)
            .limit(limit)
            .offset(offset)
        )
        .mappings()
        .all()
    )


def set_status(db: Session, group_id: int, status: str) -> bool:
    """Resolve (stamping resolved_at) or reopen a group; False if it does not exist."""
    resolved_at = func.now() if status == "resolved" else None
    updated = db.execute(
        update(FailureGroup)
        .where(FailureGroup.id == group_id)
        .values(status=status, resolved_at=resolved_at)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return updated.rowcount > 0


def run_failures(db: Session, run_id: int):
    groups_in_run = select(Failure.group_id).where(Failure.run_id == run_id)
    first_runs = (
        select(
            Failure.group_id.label("group_id"),
            array_agg(aggregate_order_by(WorkflowRun.id, WorkflowRun.created_at, WorkflowRun.id))[
                1
            ].label("first_run_id"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id.in_(groups_in_run))
        .group_by(Failure.group_id)
        .subquery("first_runs")
    )
    return (
        db.execute(
            select(
                Failure.id.label("failure_id"),
                FailureGroup.id.label("group_id"),
                FailureGroup.title,
                TEST_NAME.label("test_name"),
                Failure.variant,
                FailureGroup.occurrence_count.label("group_occurrence_count"),
                FailureGroup.first_seen_at.label("group_first_seen_at"),
                FailureGroup.status.label("group_status"),
                (first_runs.c.first_run_id == run_id).label("is_first_occurrence"),
            )
            .join(FailureGroup, FailureGroup.id == Failure.group_id)
            .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
            .join(first_runs, first_runs.c.group_id == FailureGroup.id)
            .where(Failure.run_id == run_id)
            .order_by(FailureGroup.occurrence_count.desc(), Failure.id)
        )
        .mappings()
        .all()
    )
