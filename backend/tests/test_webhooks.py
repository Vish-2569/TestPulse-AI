import hmac
import json
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import IngestJob, Repository, WebhookDelivery

URL = "/api/webhooks/github"
SECRET = "test-only-webhook-secret"
GITHUB_ID = 1501064678


@pytest.fixture(autouse=True)
def configure_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "WEBHOOK_SECRET", SECRET)


@pytest.fixture
def db(clean_db):
    with Session(clean_db) as session:
        yield session


@pytest.fixture
def connected_repo(db):
    # Seed directly so the connect endpoint's automatic job cannot mask a missing enqueue.
    repo = Repository(github_id=GITHUB_ID, owner="Vish-2569", name="testpulse-demo")
    db.add(repo)
    db.commit()
    return repo


def send(
    client,
    *,
    delivery_id=None,
    event="workflow_run",
    action="completed",
    secret=SECRET,
    omit=None,
    body=None,
):
    if body is None:
        payload = {"repository": {"id": GITHUB_ID}, "action": action}
        body = json.dumps(payload, indent=2).encode()
    signature = hmac.new(secret.encode(), body, "sha256").hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Delivery": delivery_id or str(uuid4()),
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": f"sha256={signature}",
    }
    if omit:
        del headers[omit]
    return client.post(URL, content=body, headers=headers)


def counts(db):
    return tuple(
        db.scalar(select(func.count()).select_from(table)) for table in (WebhookDelivery, IngestJob)
    )


@pytest.mark.parametrize("event", ["workflow_run", "workflow_job"])
def test_completed_queues_one_sync(client, db, connected_repo, event, fake_github):
    response = send(client, event=event, delivery_id="delivery-1")
    assert response.status_code == 202
    job = db.scalars(select(IngestJob)).one()
    assert response.json() == {"status": "queued", "job_id": job.id}
    assert job.type == "sync_repo"
    assert job.payload == {"repo_id": connected_repo.id}
    assert job.status == "queued"
    delivery = db.get(WebhookDelivery, "delivery-1")
    assert delivery.event == event
    assert delivery.received_at.utcoffset() is not None
    assert fake_github.calls == 0
    assert fake_github.job_calls == []


def test_invalid_signature_writes_nothing(client, db, connected_repo):
    response = send(client, secret="wrong", body=b"not JSON")
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid signature"}
    assert counts(db) == (0, 0)


def test_missing_signature(client, db):
    response = send(client, omit="X-Hub-Signature-256")
    assert response.status_code == 401
    assert counts(db) == (0, 0)


@pytest.mark.parametrize("header", ["X-GitHub-Event", "X-GitHub-Delivery"])
def test_missing_delivery_metadata(client, db, header):
    assert send(client, omit=header).status_code == 400
    assert counts(db) == (0, 0)


def test_duplicate_delivery(client, db, connected_repo):
    assert send(client, delivery_id="same-id").status_code == 202
    response = send(client, delivery_id="same-id")
    assert response.status_code == 200
    assert response.json() == {"status": "duplicate"}
    assert counts(db) == (1, 1)


def test_ping(client, db):
    response = send(client, event="ping")
    assert response.status_code == 200
    assert response.json() == {"status": "pong"}
    assert counts(db) == (1, 0)


def test_unconnected_repo_is_recorded_and_ignored(client, db):
    response = send(client)
    assert response.status_code == 202
    assert response.json() == {"status": "ignored", "reason": "repository not connected"}
    assert counts(db) == (1, 0)


def test_requested_action_is_ignored(client, db, connected_repo):
    response = send(client, action="requested")
    assert response.status_code == 202
    assert response.json() == {"status": "ignored", "reason": "action not handled"}
    assert counts(db) == (1, 0)


def test_push_is_ignored(client, db, connected_repo):
    response = send(client, event="push")
    assert response.status_code == 202
    assert response.json() == {"status": "ignored", "reason": "event not handled"}
    assert counts(db) == (1, 0)


def test_missing_secret_fails_closed(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "WEBHOOK_SECRET", None)
    response = client.post(URL)
    assert response.status_code == 503
    assert response.json() == {"detail": "Webhook secret not configured"}
    assert counts(db) == (0, 0)


def test_distinct_deliveries_reuse_queued_job(client, db, connected_repo):
    first = send(client, delivery_id="one")
    second = send(client, delivery_id="two")
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert counts(db) == (2, 1)


def test_invalid_json_does_not_consume_delivery_id(client, db, connected_repo):
    assert send(client, delivery_id="retry", body=b"not JSON").status_code == 400
    assert counts(db) == (0, 0)
    assert send(client, delivery_id="retry").status_code == 202
    assert counts(db) == (1, 1)
