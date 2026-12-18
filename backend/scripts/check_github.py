"""Check repository metadata and recent GitHub Actions runs from the command line."""

import argparse
import sys
from pathlib import Path

import httpx

if not __package__:
    # Allow direct invocation as well as python -m scripts.check_github.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.github_client import GitHubError, get_github_client


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner")
    parser.add_argument("repo")
    args = parser.parse_args()

    try:
        with get_github_client() as gh:
            repo = gh.get_repo(args.owner, args.repo)
            print(f"Repo ID: {repo['id']}")
            print(f"Full name: {repo['full_name']}")
            print(f"Default branch: {repo['default_branch']}")

            result = gh.list_workflow_runs(args.owner, args.repo, per_page=5)
            print(f"Total workflow runs: {result['total_count']}")
            print("Latest 5 runs (ID, branch, conclusion):")
            for run in result["runs"]:
                print(f"  {run['id']}, {run['head_branch']}, {run['conclusion']}")
            print(f"Rate limit remaining: {gh.rate_limit_remaining}")
    except GitHubError as exc:
        parser.exit(1, f"GitHub API error {exc.status_code}: {exc.message}\n")
    except httpx.RequestError as exc:
        parser.exit(1, f"GitHub request failed: {exc}\n")


if __name__ == "__main__":
    main()
