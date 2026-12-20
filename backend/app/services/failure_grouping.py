"""Fingerprint each failure of a run and group identical failures across runs."""

import hashlib
import logging
from dataclasses import dataclass
from functools import cached_property

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg, insert
from sqlalchemy.orm import Session

from app.github_client import (
    GitHubClient,
    GitHubError,
    LogExpired,
    LogTooLarge,
    RateLimitLow,
    check_rate_limit,
)
from app.log_excerpt import Excerpt, extract_failure_excerpt, render
from app.models import Failure, FailureGroup, Job, Repository, TestCase, TestResult, WorkflowRun
from app.normalise import build_signature, is_location_line, normalise_line
from app.queue import enqueue_analysis
from app.redaction import redact, redact_excerpt

logger = logging.getLogger(__name__)
FAILING_STATUSES = ("failed", "error")
NO_DETAILS = "(no failure details)"
TITLE_LENGTH = 200


def choose_title(signature: str) -> str:
    """Return the first signature line that is not a location or frame, else the first line."""
    lines = [line for line in signature.splitlines() if line.strip()]
    if not lines:
        return ""
    title = next((line for line in lines if not is_location_line(line)), lines[0])
    return title[:TITLE_LENGTH]


@dataclass
class _Occurrence:
    kind: str
    identity: str
    signature: str
    excerpt: str
    source: str
    source_key: str
    variant: str | None
    test_case_id: int | None = None
    test_result_id: int | None = None
    job_id: int | None = None

    @cached_property
    def fingerprint(self) -> str:
        return fingerprint(self.kind, self.identity, self.signature)


def fingerprint(kind: str, identity: str, signature: str) -> str:
    return hashlib.sha256(f"{kind}|{identity}|{signature}".encode()).hexdigest()[:16]


def _test_occurrences(db: Session, run: WorkflowRun) -> list[_Occurrence]:
    rows = db.execute(
        select(TestResult, TestCase)
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .where(TestResult.run_id == run.id, TestResult.status.in_(FAILING_STATUSES))
        .order_by(TestResult.id)
    ).all()
    occurrences = []
    for result, case in rows:
        text = redact(result.failure_message or "").text
        occurrences.append(
            _Occurrence(
                kind="test",
                identity=f"{case.classname}::{case.name}",
                signature=build_signature(text) or NO_DETAILS,
                # JUnit has no job-log offsets. Cite positions in the original message.
                excerpt=render(Excerpt(lines=list(enumerate(text.splitlines(), 1))))
                if text.strip()
                else "",
                source="junit",
                source_key=f"tr:{result.id}",
                variant=result.variant,
                test_case_id=case.id,
                test_result_id=result.id,
            )
        )
    return occurrences


def _job_occurrences(
    db: Session, gh: GitHubClient, repo: Repository, run: WorkflowRun, summary: dict
) -> list[_Occurrence]:
    jobs = db.scalars(
        select(Job).where(Job.run_id == run.id, Job.conclusion == "failure").order_by(Job.id)
    ).all()
    occurrences = []
    for job in jobs:
        check_rate_limit(gh)
        try:
            log = gh.download_job_log(repo.owner, repo.name, job.github_job_id)
        except (LogExpired, LogTooLarge) as exc:
            logger.warning("Skipping job %s of run %s: %s", job.github_job_id, run.id, exc)
            continue
        summary["logs_downloaded"] += 1
        excerpt, _ = redact_excerpt(extract_failure_excerpt(log, job.failed_step))
        rendered = render(excerpt)
        occurrences.append(
            _Occurrence(
                kind="job",
                # "tests (3.11)" and "tests (3.12)" share one identity.
                identity=normalise_line(job.name),
                signature=build_signature(rendered) or NO_DETAILS,
                excerpt=rendered,
                source="log",
                source_key=f"job:{job.id}",
                variant=job.name,
                job_id=job.id,
            )
        )
    return occurrences


def _upsert_group(
    db: Session, repo: Repository, run: WorkflowRun, item: _Occurrence
) -> tuple[int, bool]:
    """Return the group id and whether this call created it."""
    key = item.fingerprint
    group_id = db.scalar(
        insert(FailureGroup)
        .values(
            repo_id=repo.id,
            fingerprint=key,
            kind=item.kind,
            test_case_id=item.test_case_id,
            title=choose_title(item.signature),
            signature=item.signature,
            first_seen_at=run.created_at,
            last_seen_at=run.created_at,
            last_run_id=run.id,
        )
        .on_conflict_do_nothing(index_elements=["repo_id", "fingerprint"])
        .returning(FailureGroup.id)
    )
    if group_id is not None:
        return group_id, True
    existing = select(FailureGroup.id).where(
        FailureGroup.repo_id == repo.id, FailureGroup.fingerprint == key
    )
    group_id = db.scalars(existing).one()
    # Keep titles of groups created before choose_title existed up to date.
    title = choose_title(item.signature)
    db.execute(
        update(FailureGroup)
        .where(FailureGroup.id == group_id, FailureGroup.title != title)
        .values(title=title)
        .execution_options(synchronize_session=False)
    )
    return group_id, False


def refresh_group_titles(db: Session, repo_id: int) -> int:
    """Recompute titles from stored signatures; return how many changed. Commits once."""
    groups = db.scalars(
        select(FailureGroup).where(FailureGroup.repo_id == repo_id).order_by(FailureGroup.id)
    ).all()
    changed = 0
    for group in groups:
        title = choose_title(group.signature)
        if group.title != title:
            group.title = title
            changed += 1
    db.commit()
    return changed


def _refresh_group_stats(db: Session, group_ids: set[int]) -> None:
    """Recompute counts and first/last sightings from the stored occurrences."""
    stats = (
        select(
            Failure.group_id.label("group_id"),
            func.count(Failure.id).label("occurrences"),
            func.min(WorkflowRun.created_at).label("first_seen"),
            func.max(WorkflowRun.created_at).label("last_seen"),
            array_agg(
                aggregate_order_by(
                    WorkflowRun.id, WorkflowRun.created_at.desc(), WorkflowRun.id.desc()
                )
            )[1].label("last_run"),
        )
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id.in_(group_ids))
        .group_by(Failure.group_id)
        .subquery()
    )
    db.execute(
        update(FailureGroup)
        .where(FailureGroup.id == stats.c.group_id)
        .values(
            occurrence_count=stats.c.occurrences,
            first_seen_at=stats.c.first_seen,
            last_seen_at=stats.c.last_seen,
            last_run_id=stats.c.last_run,
        )
        .execution_options(synchronize_session=False)
    )


def _reopen_regressions(db: Session, group_ids: set[int], run: WorkflowRun) -> None:
    """Reopen resolved groups that failed again in a run started after they were resolved,
    and mark this run's occurrences of them as the ones that reopened the group.

    Occurrences from runs that started before the fix was marked resolved are history,
    not regressions, so they leave the group resolved.
    """
    run_started_at = run.started_at or run.created_at
    reopened = db.scalars(
        update(FailureGroup)
        .where(
            FailureGroup.id.in_(group_ids),
            FailureGroup.status == "resolved",
            FailureGroup.resolved_at < run_started_at,
        )
        .values(
            status="open",
            resolved_at=None,
            reopened_count=FailureGroup.reopened_count + 1,
        )
        .returning(FailureGroup.id)
        .execution_options(synchronize_session=False)
    ).all()
    if reopened:
        db.execute(
            update(Failure)
            .where(Failure.run_id == run.id, Failure.group_id.in_(reopened))
            .values(reopened_group=True)
            .execution_options(synchronize_session=False)
        )
    for group_id in reopened:
        logger.warning("group %s regressed", group_id)


def process_run_failures(
    db: Session, gh: GitHubClient, repo: Repository, run: WorkflowRun
) -> dict[str, int]:
    """Group the run's failures. Safe to repeat: occurrences are unique per run and source.

    Counts in the summary refer to occurrences and groups changed by this call.
    """
    summary = dict.fromkeys(
        ("test_failures", "job_failures", "groups_created", "groups_updated", "logs_downloaded"),
        0,
    )
    try:
        # Serialise concurrent processing of the same run.
        db.refresh(run, with_for_update=True)
        occurrences = _test_occurrences(db, run)
        if not occurrences:
            occurrences = _job_occurrences(db, gh, repo, run, summary)
        # A consistent order avoids deadlocks between runs creating the same groups.
        occurrences.sort(key=lambda item: (item.fingerprint, item.source_key))

        groups: dict[str, tuple[int, bool]] = {}
        for item in occurrences:
            if item.fingerprint not in groups:
                groups[item.fingerprint] = _upsert_group(db, repo, run, item)
        group_ids = {group_id for group_id, _ in groups.values()}
        if group_ids:
            # Lock in id order so concurrent runs recompute statistics one at a time.
            db.execute(
                select(FailureGroup.id)
                .where(FailureGroup.id.in_(group_ids))
                .order_by(FailureGroup.id)
                .with_for_update()
            )

        created = {group_id for group_id, is_new in groups.values() if is_new}
        updated: set[int] = set()
        for item in occurrences:
            group_id = groups[item.fingerprint][0]
            inserted = db.scalar(
                insert(Failure)
                .values(
                    group_id=group_id,
                    run_id=run.id,
                    job_id=item.job_id,
                    test_result_id=item.test_result_id,
                    source=item.source,
                    source_key=item.source_key,
                    variant=item.variant,
                    excerpt=item.excerpt,
                )
                .on_conflict_do_nothing(index_elements=["run_id", "source_key"])
                .returning(Failure.id)
            )
            if inserted is None:
                continue
            summary["test_failures" if item.kind == "test" else "job_failures"] += 1
            if group_id not in created:
                updated.add(group_id)

        if group_ids:
            _refresh_group_stats(db, group_ids)
        if updated:
            _reopen_regressions(db, updated, run)
        # Rules categorise every new group, so this does not depend on AI_ENABLED.
        for group_id in sorted(created):
            enqueue_analysis(db, group_id)
        summary["groups_created"] = len(created)
        summary["groups_updated"] = len(updated)
        run.failures_processed_at = func.now()
        db.commit()
    except Exception as exc:
        db.rollback()
        if (
            isinstance(exc, GitHubError)
            and exc.status_code in (403, 429)
            and gh.rate_limit_remaining == 0
        ):
            raise RateLimitLow.from_epoch(gh.rate_limit_reset) from exc
        raise
    return summary
