"""GET /api/ready: 200 when ready, 503 otherwise, with a per-check breakdown."""

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import models, schema_check
from app.config import get_settings
from app.db import get_db
from app.heartbeat import worker_status
from app.main import app
from app.queue import enqueue


def add_heartbeat(engine, worker_id: str, seconds_ago: float, *, stopped: bool = False) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO worker_heartbeats "
                "(worker_id, hostname, pid, started_at, last_seen_at, stopped_at) VALUES "
                "(:id, 'host-1', 4242, now() - interval '1 hour', "
                "now() - make_interval(secs => :ago), "
                "CASE WHEN :stopped THEN now() - make_interval(secs => :ago) END)"
            ),
            {"id": worker_id, "ago": seconds_ago, "stopped": stopped},
        )


def ready(client):
    response = client.get("/api/ready")
    return response.status_code, response.json()


def test_ready_when_database_schema_and_worker_are_ok(client, clean_db):
    add_heartbeat(clean_db, "w-1", 5)
    status, body = ready(client)
    assert status == 200
    assert (body["ready"], body["status"]) == (True, "ok")
    checks = body["checks"]
    assert (checks["database"], checks["schema"]) == ("ok", "ok")
    assert checks["worker"]["status"] == "ok"
    assert checks["worker"]["hostname"] == "host-1" and checks["worker"]["pid"] == 4242
    assert 4 <= checks["worker"]["age_seconds"] < 60
    assert checks["queue"] == {
        "queued": 0,
        "running": 0,
        "failed": 0,
        "oldest_queued_age_seconds": None,
    }


def test_no_worker_ever_seen_is_degraded_but_ready(client, clean_db):
    # The worker is a separate process: its absence must not pull this API out of rotation.
    status, body = ready(client)
    assert status == 200
    assert (body["ready"], body["status"]) == (True, "degraded")
    assert body["checks"]["worker"] == {
        "status": "never_seen",
        "last_seen_at": None,
        "age_seconds": None,
        "worker_id": None,
        "hostname": None,
        "pid": None,
        "stopped": None,
    }
    assert body["checks"]["database"] == "ok"


def test_a_stale_worker_is_degraded_but_ready(client, clean_db):
    stale_after = get_settings().WORKER_STALE_SECONDS
    add_heartbeat(clean_db, "w-old", stale_after + 20)
    status, body = ready(client)
    assert status == 200
    assert (body["ready"], body["status"]) == (True, "degraded")
    assert body["checks"]["worker"]["status"] == "stale"
    assert body["checks"]["worker"]["last_seen_at"] is not None


def test_a_stopped_worker_is_degraded_but_ready(client, clean_db):
    add_heartbeat(clean_db, "w-stopped", 1, stopped=True)
    status, body = ready(client)
    assert status == 200
    assert (body["ready"], body["status"]) == (True, "degraded")
    assert body["checks"]["worker"]["stopped"] is True


def test_the_newest_live_worker_wins_and_a_stopped_one_counts_as_stale(clean_db):
    add_heartbeat(clean_db, "w-stopped", 1, stopped=True)
    with Session(clean_db) as db:
        assert worker_status(db, 180)["status"] == "stale"
        assert worker_status(db, 180)["stopped"] is True
    add_heartbeat(clean_db, "w-live", 30)
    with Session(clean_db) as db:
        current = worker_status(db, 180)
    assert (current["status"], current["worker_id"]) == ("ok", "w-live")


def test_queue_stats(client, clean_db):
    add_heartbeat(clean_db, "w-1", 1)
    with Session(clean_db) as db:
        enqueue(db, "sync_repo", {"repo_id": 1})
        enqueue(db, "sync_repo", {"repo_id": 2})
        failed = enqueue(db, "sync_repo", {"repo_id": 3})
        failed.status = "failed"
        db.commit()
        db.execute(
            text(
                "UPDATE ingest_jobs SET created_at = now() - interval '90 seconds' WHERE id = :id"
            ),
            {"id": 1},
        )
        db.commit()
    status, body = ready(client)
    assert status == 200
    queue = body["checks"]["queue"]
    assert (queue["queued"], queue["running"], queue["failed"]) == (2, 0, 1)
    assert 89 <= queue["oldest_queued_age_seconds"] < 120


def test_an_outdated_schema_is_not_ready(client, clean_db, monkeypatch):
    add_heartbeat(clean_db, "w-1", 1)
    monkeypatch.setattr(schema_check, "code_head", lambda: "f00dfeedbeef")
    status, body = ready(client)
    assert status == 503
    assert (body["ready"], body["status"]) == (False, "not_ready")
    assert (body["checks"]["database"], body["checks"]["schema"]) == ("ok", "outdated")
    # Without the current schema the worker and queue tables may not exist: not checked.
    assert body["checks"]["worker"]["status"] == "unknown"
    assert body["checks"]["queue"] is None


@pytest.fixture
def unreachable_database(api_client, monkeypatch) -> Iterator[None]:
    engine = create_engine(
        "postgresql+psycopg://u:p@127.0.0.1:9/nowhere", connect_args={"connect_timeout": 2}
    )

    def broken_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, broken_session)
    yield
    engine.dispose()


def test_an_unreachable_database_is_not_ready(api_client, unreachable_database):
    status, body = ready(api_client)
    assert status == 503
    assert body == {
        "ready": False,
        "status": "not_ready",
        "checks": {
            "database": "unreachable",
            "schema": "unknown",
            "worker": {
                "status": "unknown",
                "last_seen_at": None,
                "age_seconds": None,
                "worker_id": None,
                "hostname": None,
                "pid": None,
                "stopped": None,
            },
            "queue": None,
        },
    }


def test_health_stays_ok_while_the_database_is_down(api_client, unreachable_database):
    assert api_client.get("/api/health").json() == {"status": "ok", "version": "0.1.0"}


def test_heartbeat_model_matches_the_migration(clean_db):
    with Session(clean_db) as db:
        db.add(
            models.WorkerHeartbeat(
                worker_id="w",
                hostname="h",
                pid=1,
                started_at=text("now()"),
                last_seen_at=text("now()"),
            )
        )
        db.commit()
        assert db.get(models.WorkerHeartbeat, "w").stopped_at is None
