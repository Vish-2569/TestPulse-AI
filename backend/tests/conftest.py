from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.config import get_settings
from app.db import get_db
from app.github_client import GitHubError, get_github_client
from app.main import app
from app.models import Repository


class FakeGitHubClient:
    def __init__(self) -> None:
        self.calls = 0

    def get_repo(self, owner: str, name: str) -> dict:
        self.calls += 1
        if (owner, name) != ("Vish-2569", "testpulse-demo"):
            raise GitHubError(404, "Not Found")
        return {
            "id": 123456789,
            "full_name": "Vish-2569/testpulse-demo",
            "owner": owner,
            "name": name,
            "default_branch": "main",
        }

    def close(self) -> None:
        pass


@pytest.fixture(scope="session")
def test_engine() -> Iterator[Engine]:
    with PostgresContainer("postgres:16", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        # Alembic reads the cached application settings rather than sqlalchemy.url.
        with patch.object(get_settings(), "DATABASE_URL", url):
            command.upgrade(config, "head")

        engine = create_engine(url)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def clean_db(test_engine: Engine) -> Engine:
    with test_engine.begin() as connection:
        connection.execute(delete(Repository))
    return test_engine


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    return FakeGitHubClient()


@pytest.fixture
def client(clean_db: Engine, fake_github: FakeGitHubClient) -> Iterator[TestClient]:
    def override_db() -> Iterator[Session]:
        with Session(clean_db) as session:
            yield session

    overrides = {get_db: override_db, get_github_client: lambda: fake_github}
    with patch.dict(app.dependency_overrides, overrides), TestClient(app) as test_client:
        yield test_client
