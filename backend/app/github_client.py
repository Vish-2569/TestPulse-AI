from datetime import UTC, datetime, timedelta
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
JOB_FIELDS = ("id", "name", "status", "conclusion", "started_at", "completed_at")
STEP_FIELDS = ("number", "name", "status", "conclusion")


class _RunData(dict):
    """Provide a workflow_name lookup without changing the original serialized keys."""

    def __missing__(self, key):
        if key == "workflow_name":
            return self["name"]
        raise KeyError(key)

    def get(self, key, default=None):
        return super().get("name" if key == "workflow_name" else key, default)


class GitHubError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class RateLimitLow(Exception):
    def __init__(self, reset_at: datetime) -> None:
        self.reset_at = reset_at
        super().__init__(f"rate limited until {reset_at.isoformat()}")

    @classmethod
    def from_epoch(cls, epoch: int | None) -> Self:
        # Avoid a tight retry loop if GitHub omits its reset header.
        if epoch is None:
            return cls(datetime.now(UTC) + timedelta(hours=1))
        return cls(datetime.fromtimestamp(epoch, UTC))


def check_rate_limit(gh: "GitHubClient") -> None:
    remaining = gh.rate_limit_remaining
    if remaining is not None and remaining < get_settings().RATE_LIMIT_FLOOR:
        raise RateLimitLow.from_epoch(gh.rate_limit_reset)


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
        self.rate_limit_reset: int | None = None
        self.request_count = 0

    def _get(self, path: str, *, params: dict[str, int] | None = None) -> dict:
        self.request_count += 1
        response = self._client.get(path, params=params)
        remaining = response.headers.get("x-ratelimit-remaining", "")
        self.rate_limit_remaining = int(remaining) if remaining.isdecimal() else None
        reset = response.headers.get("x-ratelimit-reset", "")
        self.rate_limit_reset = int(reset) if reset.isdecimal() else None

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
            "runs": [
                _RunData({key: run.get(key) for key in RUN_FIELDS}) for run in data["workflow_runs"]
            ],
        }

    def list_run_jobs(self, owner: str, name: str, run_id: int) -> list[dict]:
        path = f"/repos/{owner}/{name}/actions/runs/{run_id}/jobs"
        params = {"per_page": 100}
        jobs = []
        while True:
            data = self._get(path, params=params)
            for job in data["jobs"]:
                fields = {key: job.get(key) for key in JOB_FIELDS}
                fields["steps"] = [
                    {key: step.get(key) for key in STEP_FIELDS} for step in job.get("steps", [])
                ]
                jobs.append(fields)
            if not data["jobs"] or len(jobs) >= data.get("total_count", len(jobs)):
                return jobs
            check_rate_limit(self)
            params["page"] = params.get("page", 1) + 1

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
