import httpx
import pytest
import respx

from app.github_client import GitHubClient, GitHubError

BASE_URL = "https://api.github.test"
REPO_URL = f"{BASE_URL}/repos/example/project"
REPO = {
    "id": 42,
    "full_name": "example/project",
    "owner": {"login": "example", "id": 7},
    "name": "project",
    "default_branch": "main",
    "private": False,
}


@respx.mock
def test_rate_limit_reset_and_request_count():
    respx.get(REPO_URL).mock(
        side_effect=[
            httpx.Response(200, json=REPO, headers={"X-RateLimit-Reset": "1900000000"}),
            httpx.Response(404, json={"message": "Not Found"}),
        ]
    )
    with GitHubClient(None, BASE_URL) as gh:
        assert gh.request_count == 0
        gh.get_repo("example", "project")
        assert gh.rate_limit_reset == 1900000000
        with pytest.raises(GitHubError):
            gh.get_repo("example", "project")
        assert gh.rate_limit_reset is None
        assert gh.request_count == 2


@respx.mock
def test_get_repo_fields_and_headers():
    route = respx.get(REPO_URL).respond(200, json=REPO)
    with GitHubClient("test-token", BASE_URL) as gh:
        assert gh.get_repo("example", "project") == {
            "id": 42,
            "full_name": "example/project",
            "owner": "example",
            "name": "project",
            "default_branch": "main",
        }

    headers = route.calls.last.request.headers
    assert headers["Authorization"] == "Bearer test-token"
    assert headers["Accept"] == "application/vnd.github+json"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert headers["User-Agent"] == "TestPulse"


@respx.mock
def test_get_repo_raises_github_error_on_404():
    respx.get(REPO_URL).respond(404, json={"message": "Repository not found"})
    with GitHubClient(None, BASE_URL) as gh, pytest.raises(GitHubError) as exc:
        gh.get_repo("example", "project")

    assert exc.value.status_code == 404
    assert exc.value.message == "Repository not found"


@respx.mock
def test_list_workflow_runs_maps_fields_and_paginates():
    run = {
        "id": 123,
        "name": "CI",
        "head_branch": "main",
        "head_sha": "abc123",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "run_attempt": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "run_started_at": "2026-01-01T00:00:01Z",
        "updated_at": "2026-01-01T00:01:00Z",
    }
    respx.get(f"{REPO_URL}/actions/runs", params={"per_page": 1, "page": 2}).respond(
        200, json={"total_count": 8, "workflow_runs": [{**run, "workflow_id": 99}]}
    )
    with GitHubClient(None, BASE_URL) as gh:
        result = gh.list_workflow_runs("example", "project", per_page=1, page=2)

    assert result == {"total_count": 8, "runs": [run]}


@respx.mock
def test_rate_limit_tracks_each_response_including_errors():
    respx.get(REPO_URL).mock(
        side_effect=[
            httpx.Response(200, json=REPO, headers={"x-ratelimit-remaining": "42"}),
            httpx.Response(
                403, json={"message": "Limit reached"}, headers={"X-RateLimit-Remaining": "0"}
            ),
            httpx.Response(200, json=REPO),
        ]
    )
    with GitHubClient(None, BASE_URL) as gh:
        assert gh.rate_limit_remaining is None
        gh.get_repo("example", "project")
        assert gh.rate_limit_remaining == 42
        with pytest.raises(GitHubError):
            gh.get_repo("example", "project")
        assert gh.rate_limit_remaining == 0
        gh.get_repo("example", "project")
        assert gh.rate_limit_remaining is None


@respx.mock
def test_no_authorization_header_without_token():
    route = respx.get(REPO_URL).respond(200, json=REPO)
    with GitHubClient(None, BASE_URL) as gh:
        gh.get_repo("example", "project")

    assert "Authorization" not in route.calls.last.request.headers


@respx.mock
def test_list_run_jobs_maps_jobs_and_steps():
    step = {"number": 1, "name": "Run pytest", "status": "completed", "conclusion": "failure"}
    job = {
        "id": 456,
        "name": "backend",
        "status": "completed",
        "conclusion": "failure",
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-01T00:01:00Z",
    }
    respx.get(f"{REPO_URL}/actions/runs/123/jobs", params={"per_page": 100}).respond(
        200,
        json={
            "total_count": 1,
            "jobs": [{**job, "run_id": 123, "steps": [{**step, "started_at": job["started_at"]}]}],
        },
    )
    with GitHubClient(None, BASE_URL) as gh:
        assert gh.list_run_jobs("example", "project", 123) == [{**job, "steps": [step]}]
