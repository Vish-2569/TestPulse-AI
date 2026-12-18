import json
from typing import Annotated, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import Repository, WebhookDelivery
from app.queue import enqueue_sync
from app.webhook_security import verify_signature

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


class Delivery(NamedTuple):
    delivery_id: str
    event: str
    body: bytes


async def _verified_delivery(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Delivery:
    secret = settings.WEBHOOK_SECRET
    if not secret or not secret.strip():
        raise HTTPException(status_code=503, detail="Webhook secret not configured")
    body = await request.body()
    if not verify_signature(secret, body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=401, detail="Invalid signature")

    event = request.headers.get("X-GitHub-Event", "").strip()
    delivery_id = request.headers.get("X-GitHub-Delivery", "").strip()
    if not event or not delivery_id:
        raise HTTPException(status_code=400, detail="Missing X-GitHub-Event or X-GitHub-Delivery")
    return Delivery(delivery_id, event, body)


@router.post("/github", responses={202: {"description": "Queued or ignored"}})
def github_webhook(
    delivery: Annotated[Delivery, Depends(_verified_delivery)],
    db: Annotated[Session, Depends(get_db)],
    response: Response,
) -> dict[str, str | int]:
    with db.begin():
        recorded = db.scalar(
            insert(WebhookDelivery)
            .values(delivery_id=delivery.delivery_id, event=delivery.event)
            .on_conflict_do_nothing(index_elements=[WebhookDelivery.delivery_id])
            .returning(WebhookDelivery.delivery_id)
        )
        if recorded is None:
            return {"status": "duplicate"}
        if delivery.event == "ping":
            return {"status": "pong"}

        response.status_code = status.HTTP_202_ACCEPTED
        if delivery.event not in ("workflow_run", "workflow_job"):
            return {"status": "ignored", "reason": "event not handled"}
        try:
            payload = json.loads(delivery.body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Expected a JSON object")
        if payload.get("action") != "completed":
            return {"status": "ignored", "reason": "action not handled"}

        repository = payload.get("repository")
        github_id = repository.get("id") if isinstance(repository, dict) else None
        if type(github_id) is not int or not 0 < github_id < 2**63:
            raise HTTPException(status_code=400, detail="Invalid repository ID")
        try:
            repo_id = db.scalars(
                select(Repository.id).where(Repository.github_id == github_id)
            ).one()
            job, _ = enqueue_sync(db, repo_id)
        except NoResultFound:
            return {"status": "ignored", "reason": "repository not connected"}
        return {"status": "queued", "job_id": job.id}
