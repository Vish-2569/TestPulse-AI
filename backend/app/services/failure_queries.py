"""Read and update queries for failure groups. Lists use aggregated SQL, never per-group queries."""

from datetime import timedelta
from typing import Literal

from sqlalchemy import Select, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlalchemy.orm import Session

from app.models import Failure, FailureGroup, FlakyScore, Job, Repository, TestCase, WorkflowRun
from app.services.ai_analysis import analysis_badges
from app.services.group_titles import with_display_titles
from app.services.repo_summary import html_url

StatusFilter = Literal["open", "resolved", "all"]
SortKey = Literal["last_seen", "first_seen", "occurrences"]
SHORT_SHA = 7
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
            FailureGroup.resolved_at,
            func.coalesce(stats.c.branches, []).label("branches"),
            IS_NEW.label("is_new"),
            *badges.columns(),
        )
        .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
        .outerjoin(stats, stats.c.group_id == FailureGroup.id)
    )
    query = badges.join(query, FailureGroup.id)
    if branch is not None:
        query = query.where(stats.c.branch_count > 0)
    return query, occurrences


def _search_pattern(q: str) -> str:
    """A case-insensitive substring pattern with LIKE wildcards in the input escaped."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_groups(
    db: Session,
    repo_id: int,
    *,
    status: StatusFilter,
    kind: str | None,
    category: str | None = None,
    q: str | None = None,
    branch: str | None,
    cluster_id: int | None,
    sort: SortKey,
    page: int,
    page_size: int,
) -> dict:
    query, occurrences = _groups_query(branch)
    query = query.where(FailureGroup.repo_id == repo_id)
    if status != "all":
        query = query.where(FailureGroup.status == status)
    if kind is not None:
        query = query.where(FailureGroup.kind == kind)
    if category is not None:
        # The preferred category: a usable current AI answer, otherwise the rules result.
        query = query.where(query.selected_columns.category == category)
    if q:
        pattern = _search_pattern(q.strip())
        query = query.where(
            or_(
                FailureGroup.title.ilike(pattern, escape="\\"),
                func.coalesce(TEST_NAME, "").ilike(pattern, escape="\\"),
            )
        )
    if cluster_id is not None:
        query = query.where(FailureGroup.cluster_id == cluster_id)
    # Newest first for both dates; ties fall back to the highest id for a stable order.
    if sort == "first_seen":
        order = [FailureGroup.first_seen_at.desc().nulls_last(), FailureGroup.id.desc()]
    elif sort == "occurrences":
        order = [
            func.coalesce(occurrences, 0).desc(),
            FailureGroup.last_seen_at.desc().nulls_last(),
            FailureGroup.id.desc(),
        ]
    else:
        order = [FailureGroup.last_seen_at.desc().nulls_last(), FailureGroup.id.desc()]
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(*order).limit(page_size).offset((page - 1) * page_size))
    items = with_display_titles(db, rows.mappings())
    return {"items": items, "total": total, "page": page, "page_size": page_size}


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


def get_group(db: Session, group_id: int) -> dict | None:
    query, _ = _groups_query()
    row = db.execute(query.where(FailureGroup.id == group_id)).mappings().one_or_none()
    return None if row is None else with_display_titles(db, [row])[0]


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
        related = with_display_titles(db, related)
    spread = db.execute(
        select(
            func.count(Failure.variant.distinct()).label("variants"),
            func.count(WorkflowRun.head_branch.distinct()).label("branches"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id == group_id)
    ).one()
    return {
        **group,
        "signature": stored.signature,
        "fingerprint": stored.fingerprint,
        "variant_count": spread.variants,
        "branch_count": spread.branches,
        "latest_excerpt": latest_excerpt,
        "flaky": flaky,
        "related_groups": related,
    }


def list_occurrences(db: Session, group_id: int, *, page: int, page_size: int) -> dict:
    """Newest first. is_first marks the group's oldest occurrence, wherever it falls in the pages."""
    first_failure = (
        select(Failure.id)
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id == group_id)
        .order_by(WorkflowRun.created_at, WorkflowRun.id, Failure.id)
        .limit(1)
        .scalar_subquery()
    )
    total = db.scalar(select(func.count()).where(Failure.group_id == group_id))
    rows = db.execute(
        select(
            Failure.id.label("failure_id"),
            WorkflowRun.id.label("run_id"),
            WorkflowRun.github_run_id,
            WorkflowRun.run_number,
            WorkflowRun.workflow_name,
            WorkflowRun.run_attempt,
            WorkflowRun.head_branch,
            WorkflowRun.head_sha,
            WorkflowRun.created_at.label("run_created_at"),
            Failure.variant,
            Failure.source,
            Job.name.label("job_name"),
            TEST_NAME.label("test_name"),
            (Failure.id == first_failure).label("is_first"),
            Repository.owner,
            Repository.name.label("repo_name"),
            func.left(Failure.excerpt, EXCERPT_LIMIT).label("excerpt"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .join(FailureGroup, FailureGroup.id == Failure.group_id)
        .join(Repository, Repository.id == FailureGroup.repo_id)
        .outerjoin(Job, Job.id == Failure.job_id)
        .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
        .where(Failure.group_id == group_id)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc(), Failure.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).mappings()
    items = []
    for row in rows:
        item = {key: value for key, value in row.items() if key not in ("owner", "repo_name")}
        repo = Repository(owner=row["owner"], name=row["repo_name"])
        item["short_sha"] = row["head_sha"][:SHORT_SHA]
        item["html_url"] = html_url(repo, row["github_run_id"], row["run_attempt"])
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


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


TRIAGE_ORDER = ("regression", "new", "known_flaky", "seen_before")


def failure_triage(run_ids: list[int]):
    """One row per failure of the given runs with its triage label.

    regression  - this occurrence reopened its resolved group (Failure.reopened_group)
    new         - the run holds the group's first occurrence
    known_flaky - the test is currently scored "flaky" on the default branch. Flaky scores
                  keep no history, so this is the state now, not at the time of the run.
    seen_before - anything else
    The first matching label wins, in that order.
    """
    groups_in_runs = select(Failure.group_id).where(Failure.run_id.in_(run_ids))
    first_runs = (
        select(
            Failure.group_id.label("group_id"),
            array_agg(aggregate_order_by(WorkflowRun.id, WorkflowRun.created_at, WorkflowRun.id))[
                1
            ].label("first_run_id"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id.in_(groups_in_runs))
        .group_by(Failure.group_id)
        .subquery("first_runs")
    )
    label = case(
        (Failure.reopened_group, "regression"),
        (first_runs.c.first_run_id == Failure.run_id, "new"),
        (FlakyScore.state == "flaky", "known_flaky"),
        else_="seen_before",
    )
    return (
        select(
            Failure.id.label("failure_id"),
            Failure.run_id.label("run_id"),
            Failure.group_id.label("group_id"),
            first_runs.c.first_run_id,
            label.label("triage"),
        )
        .join(first_runs, first_runs.c.group_id == Failure.group_id)
        .join(FailureGroup, FailureGroup.id == Failure.group_id)
        .outerjoin(FlakyScore, FlakyScore.test_case_id == FailureGroup.test_case_id)
        .where(Failure.run_id.in_(run_ids))
        .subquery("triage")
    )


def run_failures(db: Session, run_id: int):
    """The run's failures, most urgent triage label first."""
    triage = failure_triage([run_id])
    badges = analysis_badges()
    priority = case(
        {label: index for index, label in enumerate(TRIAGE_ORDER)}, value=triage.c.triage
    )
    query = (
        select(
            Failure.id.label("failure_id"),
            FailureGroup.id.label("group_id"),
            FailureGroup.kind,
            FailureGroup.title,
            FailureGroup.test_case_id.label("test_id"),
            TEST_NAME.label("test_name"),
            Failure.variant,
            FailureGroup.occurrence_count.label("group_occurrence_count"),
            FailureGroup.first_seen_at.label("group_first_seen_at"),
            FailureGroup.status.label("group_status"),
            (triage.c.first_run_id == run_id).label("is_first_occurrence"),
            triage.c.triage,
            *badges.columns(),
        )
        .join(triage, triage.c.failure_id == Failure.id)
        .join(FailureGroup, FailureGroup.id == Failure.group_id)
        .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
    )
    query = badges.join(query, FailureGroup.id).order_by(
        priority, FailureGroup.occurrence_count.desc(), Failure.id
    )
    return with_display_titles(db, db.execute(query).mappings().all(), id_key="group_id")
