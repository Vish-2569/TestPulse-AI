"""Score flaky tests for one repository with `python -m scripts.score_flaky <repo_id>`."""

import argparse

from sqlalchemy import case, select

from app.db import SessionLocal
from app.models import FlakyScore, Repository, TestCase
from app.services.flaky import score_repository


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_id", type=int)
    args = parser.parse_args()

    with SessionLocal() as db:
        repo = db.get(Repository, args.repo_id)
        if repo is None:
            parser.exit(1, f"Repository {args.repo_id} is not connected\n")
        summary = score_repository(db, repo)
        group = case({"flaky": 0, "failing": 1}, value=FlakyScore.state, else_=2)
        rows = db.execute(
            select(FlakyScore, TestCase.classname, TestCase.name)
            .join(TestCase, TestCase.id == FlakyScore.test_case_id)
            .where(TestCase.repo_id == repo.id)
            .order_by(group, FlakyScore.score.desc(), TestCase.classname, TestCase.name)
        )
        for score, classname, name in rows:
            flip_rate = "-" if score.flip_rate is None else f"{score.flip_rate:.2f}"
            commits = ",".join(score.flaky_commits) or "-"
            reason = score.reasons[0] if score.reasons else ""
            test = f"{classname}::{name}" if classname else name
            print(
                f"{score.state:<17} score={score.score:.3f} runs={score.runs_considered} "
                f"failures={score.failures} flips={score.flips} flip_rate={flip_rate} "
                f"commits={commits}  {test}  {reason}"
            )
        print(", ".join(f"{key}={value}" for key, value in summary.items()))


if __name__ == "__main__":
    main()
