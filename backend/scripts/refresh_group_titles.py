"""Recompute failure group titles with `python -m scripts.refresh_group_titles <repo_id>`."""

import argparse

from app.db import SessionLocal
from app.models import Repository
from app.services.failure_grouping import refresh_group_titles


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_id", type=int)
    args = parser.parse_args()

    with SessionLocal() as db:
        if db.get(Repository, args.repo_id) is None:
            parser.exit(1, f"Repository {args.repo_id} is not connected\n")
        changed = refresh_group_titles(db, args.repo_id)
    print(f"Updated {changed} group title{'s' if changed != 1 else ''}.")


if __name__ == "__main__":
    main()
