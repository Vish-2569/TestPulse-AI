from types import TracebackType
from typing import Self

import httpx

from app.config import get_settings

RUN_FIELDS = (
    "id",
    "name",
    "head_branch",
    "head_sha",
    "event",
    "status",
    "conclusion",
    "run_attempt",
    "created_at",
    "run_started_at",
    "updated_at",
)


class GitHubError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class GitHubClient:
    def __init__(self, token: str | None, base_url: str, timeout: float = 10.0) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "TestPulse",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(base_url=base_url, headers=headers, timeout=timeout)
        self.rate_limit_remaining: int | None = None

    def _get(self, path: str, *, params: dict[str, int] | None = None) -> dict:
        response = self._client.get(path, params=params)
        remaining = response.headers.get("x-ratelimit-remaining", "")
        self.rate_limit_remaining = int(remaining) if remaining.isdecimal() else None

        if not response.is_success:
            try:
                error = response.json()
            except ValueError:
                error = None
            message = error.get("message") if isinstance(error, dict) else None
            raise GitHubError(response.status_code, message or response.reason_phrase)
        return response.json()

    def get_repo(self, owner: str, name: str) -> dict:
        repo = self._get(f"/repos/{owner}/{name}")
        return {
            "id": repo["id"],
            "full_name": repo["full_name"],
            "owner": repo["owner"]["login"],
            "name": repo["name"],
            "default_branch": repo["default_branch"],
        }

    def list_workflow_runs(self, owner: str, name: str, per_page: int = 100, page: int = 1) -> dict:
        data = self._get(
            f"/repos/{owner}/{name}/actions/runs",
            params={"per_page": per_page, "page": page},
        )
        return {
            "total_count": data["total_count"],
            "runs": [{key: run.get(key) for key in RUN_FIELDS} for run in data["workflow_runs"]],
        }

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def get_github_client() -> GitHubClient:
    settings = get_settings()
    return GitHubClient(token=settings.GITHUB_TOKEN, base_url=settings.GITHUB_API_URL)
