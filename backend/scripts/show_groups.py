"""List failure groups for one repository with `python -m scripts.show_groups <repo_id>`."""

import argparse

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Failure, FailureGroup, Repository, TestCase
from app.services.ai_analysis import analysis_badges


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_id", type=int)
    args = parser.parse_args()

    with SessionLocal() as db:
        if db.get(Repository, args.repo_id) is None:
            parser.exit(1, f"Repository {args.repo_id} is not connected\n")
        badges = analysis_badges()
        rows = db.execute(
            select(
                FailureGroup,
                TestCase.classname,
                TestCase.name,
                badges.c.ai_status,
                badges.c.ai_category,
            )
            .outerjoin(badges, badges.c.failure_group_id == FailureGroup.id)
            .outerjoin(TestCase, TestCase.id == FailureGroup.test_case_id)
            .where(FailureGroup.repo_id == args.repo_id)
            .order_by(FailureGroup.occurrence_count.desc(), FailureGroup.id)
        ).all()
        # Job groups have no test case; show the job name from their newest occurrence.
        job_names = dict(
            db.execute(
                select(Failure.group_id, Failure.variant)
                .join(FailureGroup, FailureGroup.id == Failure.group_id)
                .where(FailureGroup.repo_id == args.repo_id, FailureGroup.kind == "job")
                .order_by(Failure.group_id, Failure.id)
            ).all()
        )
        if not rows:
            print("No failure groups yet.")
        for group, classname, name, status, category in rows:
            if group.kind == "test":
                subject = f"{classname}::{name}" if classname else (name or "(deleted test)")
            else:
                subject = job_names.get(group.id) or "(unknown job)"
            first = group.first_seen_at.date() if group.first_seen_at else "-"
            last = group.last_seen_at.date() if group.last_seen_at else "-"
            cluster = group.cluster_id if group.cluster_id is not None else "-"
            print(
                f"{group.id:>5}  {group.kind:<4}  {group.occurrence_count:>4}  {first}  {last}  "
                f"cluster={cluster}  ai_status={status or '-'}  ai_category={category or '-'}  "
                f"{subject}  {group.title}"
            )


if __name__ == "__main__":
    main()
