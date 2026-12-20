import logging

import httpx
import pytest
import respx

from app.github_client import (
    ArtifactTooLarge,
    GitHubClient,
    GitHubError,
    LogExpired,
    LogTooLarge,
)
from app.worker import configure_logging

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
        "run_number": 22,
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


@respx.mock
def test_list_run_artifacts():
    artifact = {"id": 98, "name": "test-results", "size_in_bytes": 500, "expired": False}
    respx.get(f"{REPO_URL}/actions/runs/123/artifacts", params={"per_page": 100}).respond(
        200, json={"total_count": 1, "artifacts": [{**artifact, "extra": "unused"}]}
    )
    with GitHubClient(None, BASE_URL) as gh:
        assert gh.list_run_artifacts("example", "project", 123) == [artifact]


@respx.mock
def test_download_follows_redirect_without_forwarding_authorization():
    storage_url = "https://storage.example.test/report.zip"
    respx.get(f"{REPO_URL}/actions/artifacts/98/zip").respond(
        302, headers={"Location": storage_url, "X-RateLimit-Remaining": "300"}
    )
    storage = respx.get(storage_url).respond(200, content=b"report")
    with GitHubClient("test-token", BASE_URL) as gh:
        assert gh.download_artifact_zip("example", "project", 98, max_bytes=6) == b"report"
        assert gh.rate_limit_remaining == 300
    assert "Authorization" not in storage.calls.last.request.headers


@respx.mock
def test_download_stops_stream_at_limit():
    def chunks():
        yield b"1234"
        yield b"5"
        pytest.fail("Client continued reading after the size limit")

    respx.get(f"{REPO_URL}/actions/artifacts/98/zip").mock(
        return_value=httpx.Response(200, content=chunks())
    )
    with GitHubClient(None, BASE_URL) as gh, pytest.raises(ArtifactTooLarge):
        gh.download_artifact_zip("example", "project", 98, max_bytes=4)


@pytest.fixture
def worker_logging():
    # Alembic's fileConfig in the migration fixture disables loggers that already exist.
    loggers = [logging.getLogger(name) for name in ("app.github_client", "httpx", "httpcore")]
    saved = [(logger.level, logger.disabled) for logger in loggers]
    for logger in loggers:
        logger.disabled = False
    configure_logging()
    yield
    for logger, (level, disabled) in zip(loggers, saved, strict=True):
        logger.setLevel(level)
        logger.disabled = disabled


def test_logs_never_include_signed_download_url(worker_logging, caplog):
    caplog.set_level(logging.DEBUG)
    storage_url = "https://storage.example.test/report.zip?sig=secret123"
    with respx.mock:
        respx.get(f"{REPO_URL}/actions/runs/123/artifacts").respond(
            200, json={"total_count": 0, "artifacts": []}
        )
        respx.get(f"{REPO_URL}/actions/artifacts/98/zip").respond(
            302, headers={"Location": storage_url}
        )
        respx.get(storage_url).respond(200, content=b"report")
        with GitHubClient("test-token", BASE_URL) as gh:
            gh.list_run_artifacts("example", "project", 123)
            assert gh.download_artifact_zip("example", "project", 98, max_bytes=6) == b"report"

    messages = [record.getMessage() for record in caplog.records]
    assert "GitHub GET /repos/example/project/actions/runs/123/artifacts -> 200" in messages
    assert "downloaded artifact 98 (6 bytes)" in messages
    for text in [*messages, caplog.text]:
        assert "sig=" not in text
        assert "secret123" not in text
        assert "per_page" not in text
        assert "test-token" not in text


JOB_LOG_URL = f"{REPO_URL}/actions/jobs/55/logs"
SIGNED_LOG_URL = "https://logs.example.test/job.txt?sig=secret456"


def test_download_job_log_redirect(worker_logging, caplog):
    caplog.set_level(logging.DEBUG)
    with respx.mock:
        respx.get(JOB_LOG_URL).respond(302, headers={"Location": SIGNED_LOG_URL})
        storage = respx.get(SIGNED_LOG_URL).respond(200, content="line one\nlíne two\n".encode())
        with GitHubClient("test-token", BASE_URL) as gh:
            assert gh.download_job_log("example", "project", 55) == "line one\nlíne two\n"
            assert gh.request_count == 1

    assert "Authorization" not in storage.calls.last.request.headers
    messages = [record.getMessage() for record in caplog.records]
    assert "GitHub GET /repos/example/project/actions/jobs/55/logs -> 200" in messages
    for text in [*messages, caplog.text]:
        assert "sig=" not in text
        assert "secret456" not in text


@respx.mock
def test_download_job_log_expired():
    respx.get(JOB_LOG_URL).respond(410, json={"message": "Gone"})
    with GitHubClient(None, BASE_URL) as gh, pytest.raises(LogExpired):
        gh.download_job_log("example", "project", 55)


@respx.mock
def test_download_job_log_size_limit():
    respx.get(JOB_LOG_URL).respond(302, headers={"Location": SIGNED_LOG_URL})
    respx.get(SIGNED_LOG_URL).respond(200, content=b"x" * 11)
    with GitHubClient(None, BASE_URL) as gh, pytest.raises(LogTooLarge):
        gh.download_job_log("example", "project", 55, max_bytes=10)


@respx.mock
def test_download_job_log_other_errors():
    respx.get(JOB_LOG_URL).respond(404, json={"message": "Not Found"})
    with GitHubClient(None, BASE_URL) as gh, pytest.raises(GitHubError) as error:
        gh.download_job_log("example", "project", 55)
    assert error.value.status_code == 404
