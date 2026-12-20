"""Fill NULL run_number (and other newly added run fields) from the GitHub runs list.

Run with `python -m scripts.backfill_run_numbers [--repo-id N] [--dry-run]`. Read-only towards
GitHub: it only lists workflow runs, newest first, and stops as soon as every gap is filled.
"""

import argparse
from contextlib import closing

from sqlalchemy import select

from app.db import SessionLocal
from app.github_client import GitHubError, RateLimitLow, get_github_client
from app.models import Repository
from app.services.backfill import backfill_missing_fields


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-id", type=int, help="Only this repository (default: all)")
    parser.add_argument(
        "--dry-run", action="store_true", help="Count what would change; write nothing"
    )
    args = parser.parse_args(argv)

    totals = {"updated": 0, "api_calls": 0, "remaining": 0}
    with SessionLocal() as db, closing(get_github_client()) as github:
        query = select(Repository).order_by(Repository.id)
        if args.repo_id is not None:
            query = query.where(Repository.id == args.repo_id)
        repos = db.scalars(query).all()
        if not repos:
            parser.exit(1, "No matching repository is connected.\n")
        for repo in repos:
            try:
                report = backfill_missing_fields(db, github, repo, dry_run=args.dry_run)
            except (RateLimitLow, GitHubError) as exc:
                print(f"{repo.owner}/{repo.name}: stopped: {exc}")
                continue
            verb = "would update" if args.dry_run else "updated"
            print(
                f"{repo.owner}/{repo.name}: {report['missing']} rows missing, {verb} "
                f"{report['updated']}, {report['remaining']} not found on GitHub, "
                f"{report['api_calls']} API calls"
            )
            for key in totals:
                totals[key] += report[key]
    verb = "Would update" if args.dry_run else "Updated"
    print(f"{verb} {totals['updated']} rows with {totals['api_calls']} API calls")


if __name__ == "__main__":
    main()
