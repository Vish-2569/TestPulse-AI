import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx._transports.default as httpx_transport
import httpx2
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app import (
    clock,
    models,  # noqa: F401 - registers every table on Base.metadata
)
from app import db as app_db
from app.auth import CSRF_HEADER, SESSION_COOKIE, create_session
from app.config import get_settings
from app.db import Base, get_db
from app.github_client import ArtifactTooLarge, GitHubError, get_github_client
from app.main import app
from app.ratelimit import limiter
from tests import TEST_ADMIN_PASSWORD  # noqa: F401 - re-exported for tests

# Settings (including the test admin account) are set explicitly in tests/__init__.py.

# Every application table; alembic_version is not part of the models' metadata.
_TRUNCATE_ALL = text(
    "TRUNCATE "
    + ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    + " RESTART IDENTITY CASCADE"
)


def _fake_run(run_id: int, branch: str, conclusion: str | None) -> dict:
    date = f"2026-01-{run_id:02d}"
    return {
        "id": run_id,
        "run_number": 20 + run_id,
        "run_attempt": 1,
        "name": "CI",
        "workflow_name": "CI",
        "head_sha": f"{run_id:040x}",
        "head_branch": branch,
        "event": "push",
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "created_at": f"{date}T12:00:00Z",
        "run_started_at": f"{date}T12:00:10Z",
        "updated_at": f"{date}T12:02:10Z",
    }


class FakeGitHubClient:
    def __init__(self) -> None:
        self.calls = 0
        self.request_count = 0
        self.rate_limit_remaining: int | None = None
        self.rate_limit_reset: int | None = None
        self.run_pages: list[int] = []
        self.job_calls: list[int] = []
        self.artifacts: dict[int, list[dict]] = {}
        self.archives: dict[int, bytes] = {}
        self.artifact_calls: list[int] = []
        self.downloads: list[int] = []
        # Job logs keyed by GitHub job id; a value may be an exception to raise.
        self.logs: dict[int, str | Exception] = {}
        self.log_downloads: list[int] = []
        self.runs = [
            _fake_run(3, "main", None),
            _fake_run(2, "scenario/timeout", "failure"),
            _fake_run(1, "main", "success"),
        ]

    def get_repo(self, owner: str, name: str) -> dict:
        self.calls += 1
        self.request_count += 1
        if (owner, name) != ("Vish-2569", "testpulse-demo"):
            raise GitHubError(404, "Not Found")
        return {
            "id": 123456789,
            "full_name": "Vish-2569/testpulse-demo",
            "owner": owner,
            "name": name,
            "default_branch": "main",
        }

    def list_workflow_runs(self, owner: str, name: str, per_page: int = 100, page: int = 1) -> dict:
        self.request_count += 1
        self.run_pages.append(page)
        start = (page - 1) * per_page
        return {"total_count": len(self.runs), "runs": self.runs[start : start + per_page]}

    def list_run_jobs(self, owner: str, name: str, run_id: int) -> list[dict]:
        self.request_count += 1
        self.job_calls.append(run_id)
        run = next(item for item in self.runs if item["id"] == run_id)
        if run["status"] != "completed":
            return []
        jobs = []
        for number, job_name in enumerate(("backend", "frontend"), 1):
            conclusion = run["conclusion"] if job_name == "backend" else "success"
            jobs.append(
                {
                    "id": run_id * 10 + number,
                    "name": job_name,
                    "status": "completed",
                    "conclusion": conclusion,
                    "started_at": run["run_started_at"],
                    "completed_at": run["updated_at"],
                    "steps": [
                        {
                            "number": 1,
                            "name": "Checkout",
                            "status": "completed",
                            "conclusion": "success",
                        },
                        {
                            "number": 2,
                            "name": "Run pytest" if job_name == "backend" else "Run Vitest",
                            "status": "completed",
                            "conclusion": conclusion,
                        },
                    ],
                }
            )
        return jobs

    def list_run_artifacts(self, owner: str, name: str, run_id: int) -> list[dict]:
        self.request_count += 1
        self.artifact_calls.append(run_id)
        return self.artifacts.get(run_id, [])

    def download_artifact_zip(
        self, owner: str, name: str, artifact_id: int, max_bytes: int
    ) -> bytes:
        self.request_count += 1
        self.downloads.append(artifact_id)
        data = self.archives[artifact_id]
        if len(data) > max_bytes:
            raise ArtifactTooLarge(f"ZIP exceeds {max_bytes} bytes")
        return data

    def close(self) -> None:
        pass

    def download_job_log(
        self, owner: str, name: str, job_id: int, max_bytes: int = 5_000_000
    ) -> str:
        self.request_count += 1
        self.log_downloads.append(job_id)
        log = self.logs.get(job_id, "")
        if isinstance(log, Exception):
            raise log
        return log


@pytest.fixture(scope="session", autouse=True)
def block_real_gemini_requests() -> Iterator[None]:
    """Refuse every real request made through httpx2, the HTTP library google-genai uses.

    respx only intercepts httpx, so without this guard an SDK call would reach Google.
    Tests that exercise the SDK replace HTTPTransport.handle_request with a local handler.
    """

    def refuse(self, request):
        raise RuntimeError(
            f"Real network call blocked in tests: {request.method} {request.url.host}"
        )

    async def refuse_async(self, request):
        raise RuntimeError(
            f"Real network call blocked in tests: {request.method} {request.url.host}"
        )

    with (
        patch.object(get_settings(), "AI_ENABLED", False),
        patch.object(httpx2.HTTPTransport, "handle_request", refuse),
        patch.object(httpx2.AsyncHTTPTransport, "handle_async_request", refuse_async),
    ):
        yield


@pytest.fixture(scope="session", autouse=True)
def shared_tls_context() -> Iterator[None]:
    """Reuse one TLS context for every httpx client in the test session.

    httpx reloads the CA bundle for each new client, which costs about 1 s on this
    Windows machine. The tests mock all HTTP traffic with respx, so a shared default
    context changes nothing they check. Clients with non-default TLS options still get
    their own context. This patches a private httpx module (pinned in requirements).
    """
    from google.genai._api_client import BaseApiClient

    original = httpx_transport.create_ssl_context
    shared = original()

    def create_ssl_context(verify=True, cert=None, trust_env=True):
        if verify is True and cert is None and trust_env is True:
            return shared
        return original(verify=verify, cert=cert, trust_env=trust_env)

    # The SDK also loads a CA bundle for its unused WebSocket client on every
    # construction. Supply the same verified context, leaving the HTTP SDK intact.
    websocket_options = BaseApiClient._ensure_websocket_ssl_ctx

    def websocket_context(options, vertexai=False):
        if not vertexai and not options.async_client_args:
            options = options.model_copy(update={"async_client_args": {"ssl": shared}})
        return websocket_options(options, vertexai=vertexai)

    with (
        patch.object(httpx_transport, "create_ssl_context", create_ssl_context),
        patch.object(BaseApiClient, "_ensure_websocket_ssl_ctx", staticmethod(websocket_context)),
    ):
        yield


@pytest.fixture(scope="session")
def test_engine() -> Iterator[Engine]:
    # A throwaway database needs no crash durability. Without these settings a TRUNCATE
    # of the tables costs about 250 ms instead of about 30 ms, and every commit is slower.
    container = (
        PostgresContainer("postgres:16", driver="psycopg")
        .with_tmpfs_mount("/var/lib/postgresql/data")
        .with_command("postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off")
    )
    with container as postgres:
        url = postgres.get_connection_url()
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        # Alembic reads the cached application settings rather than sqlalchemy.url.
        with patch.object(get_settings(), "DATABASE_URL", url):
            command.upgrade(config, "head")
        # Alembic's logging config disables loggers that already exist; tests assert on them.
        for name, existing in logging.root.manager.loggerDict.items():
            if name.startswith("app") and isinstance(existing, logging.Logger):
                existing.disabled = False

        engine = create_engine(url)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def clean_db(test_engine: Engine) -> Engine:
    # One statement instead of one DELETE per table.
    with test_engine.begin() as connection:
        connection.execute(_TRUNCATE_ALL)
    return test_engine


class FrozenClock:
    """Replaces app.clock.utcnow; set .now to simulate an app clock skewed from the database."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def app_clock(monkeypatch) -> FrozenClock:
    frozen = FrozenClock(datetime.now(UTC).replace(microsecond=0))
    monkeypatch.setattr(clock, "utcnow", frozen)
    return frozen


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    return FakeGitHubClient()


@pytest.fixture(scope="session")
def api_client(test_engine: Engine) -> Iterator[TestClient]:
    # The app has no per-test lifespan state. Start the AnyIO portal once. Its startup checks
    # (settings, database reachable) run against the test database, never DATABASE_URL.
    with patch.object(app_db, "engine", test_engine), TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def anon_client(
    clean_db: Engine, fake_github: FakeGitHubClient, api_client: TestClient
) -> Iterator[TestClient]:
    """A visitor: no session cookie, no CSRF header."""

    def override_db() -> Iterator[Session]:
        with Session(clean_db) as session:
            yield session

    overrides = {get_db: override_db, get_github_client: lambda: fake_github}
    api_client.cookies.clear()
    with patch.dict(app.dependency_overrides, overrides):
        yield api_client
    api_client.cookies.clear()
    api_client.headers.pop(CSRF_HEADER, None)


@pytest.fixture
def client(anon_client: TestClient) -> Iterator[TestClient]:
    """Signed in as admin, sending the CSRF header like the dashboard does."""
    token, _ = create_session(get_settings())
    anon_client.cookies.set(SESSION_COOKIE, token)
    anon_client.headers[CSRF_HEADER] = "1"
    yield anon_client


@pytest.fixture(autouse=True)
def reset_rate_limits() -> Iterator[None]:
    # Limits are per process; each test starts with fresh counters.
    limiter.reset()
    yield
    limiter.reset()


# GitHub Actions reads "##[error]…" and "::error::…" in log output as workflow annotations, so a
# test id built from a realistic CI log line shows up as a fake error on the run. Parametrized
# tests must use short ids instead (pytest.param(..., id="...")).
ANNOTATION_MARKERS = ("##[", "::")


def annotation_markers_in_ids(nodeids) -> list[str]:
    """Node ids whose parameter id (the "[...]" part) contains a workflow-command marker.

    The "::" between file, class and test name is pytest's own separator and is not checked.
    """
    offenders = []
    for nodeid in nodeids:
        _, bracket, params = nodeid.partition("[")
        if bracket and any(marker in params for marker in ANNOTATION_MARKERS):
            offenders.append(nodeid)
    return offenders


def pytest_collection_modifyitems(session, config, items) -> None:
    offenders = annotation_markers_in_ids(item.nodeid for item in items)
    if offenders:
        raise pytest.UsageError(
            "Test ids must not contain '##[' or '::' (GitHub Actions would show them as "
            "annotations). Use pytest.param(..., id=...) for: " + ", ".join(offenders)
        )
