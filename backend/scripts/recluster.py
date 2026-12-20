"""Cluster near-duplicate failure groups with `python -m scripts.recluster <repo_id>`."""

import argparse

from app.db import SessionLocal
from app.models import Repository
from app.services.group_clusters import recluster_repository


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_id", type=int)
    args = parser.parse_args()

    with SessionLocal() as db:
        repo = db.get(Repository, args.repo_id)
        if repo is None:
            parser.exit(1, f"Repository {args.repo_id} is not connected\n")
        summary = recluster_repository(db, repo)
    print(
        f"groups={summary['groups']} clusters={summary['clusters']} "
        f"clustered_groups={summary['clustered_groups']}"
    )


if __name__ == "__main__":
    main()
