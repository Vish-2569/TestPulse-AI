"""Queue analyze_group for groups missing a current rules result or, with AI on, AI answer."""

import argparse

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import NoResultFound

from app.config import get_settings
from app.db import SessionLocal
from app.models import AIAnalysis, FailureGroup, IngestJob
from app.queue import enqueue_analysis
from app.services.ai_analysis import current_key, rules_key


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Maximum number of groups to queue")
    parser.add_argument("--dry-run", action="store_true", help="Only list candidate group IDs")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    ai_enabled = get_settings().AI_ENABLED
    if not ai_enabled:
        print("AI is disabled; queueing groups for the rules categoriser only.")

    def cached(key):
        return exists().where(AIAnalysis.failure_group_id == FailureGroup.id, key)

    missing = ~cached(rules_key())
    if ai_enabled:
        missing = or_(missing, ~cached(current_key()))
    active = exists().where(
        IngestJob.type == "analyze_group",
        IngestJob.status.in_(("queued", "running")),
        IngestJob.payload["group_id"].as_integer() == FailureGroup.id,
    )
    candidates = (
        select(FailureGroup.id).where(missing, ~active).order_by(FailureGroup.id).limit(args.limit)
    )
    count = 0
    with SessionLocal() as db:
        for group_id in db.scalars(candidates).all():
            if args.dry_run:
                print(f"Would enqueue analyze_group group_id={group_id}")
            else:
                try:
                    job, created = enqueue_analysis(db, group_id)
                except NoResultFound:
                    continue
                if not created:
                    continue
                print(f"group_id={group_id} job_id={job.id}")
            count += 1
        if not args.dry_run:
            db.commit()
    print(f"{'Would enqueue' if args.dry_run else 'Enqueued'} {count} jobs")


if __name__ == "__main__":
    main()
