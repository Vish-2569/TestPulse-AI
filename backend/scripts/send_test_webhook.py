"""Send a signed sample GitHub delivery to the local TestPulse API."""

import argparse
import hmac
import json
from uuid import uuid4

import httpx

from app.config import get_settings

URL = "http://127.0.0.1:8000/api/webhooks/github"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-id", default=str(uuid4()))
    parser.add_argument("--bad-signature", action="store_true")
    parser.add_argument("--event", default="workflow_run")
    parser.add_argument("--action", default="completed")
    args = parser.parse_args()

    secret = get_settings().WEBHOOK_SECRET
    if not secret or not secret.strip():
        parser.error("Set WEBHOOK_SECRET before sending a webhook")

    payload = {
        "action": args.action,
        "repository": {
            "id": 1501064678,
            "name": "testpulse-demo",
            "full_name": "Vish-2569/testpulse-demo",
            "owner": {"login": "Vish-2569"},
            "default_branch": "main",
        },
        "workflow_run": {
            "id": 12345678901,
            "name": "CI",
            "run_attempt": 1,
            "head_branch": "main",
            "head_sha": "9b46a2d839fb1bbcbfe4ec0cac58a00827e79a0e",
            "event": "push",
            "status": "queued" if args.action == "requested" else args.action,
            "conclusion": "success" if args.action == "completed" else None,
        },
        "sender": {"login": "Vish-2569"},
    }
    body = json.dumps(payload).encode("utf-8")
    digest = hmac.digest(secret.encode("utf-8"), body, "sha256").hex()
    if args.bad_signature:
        digest = ("1" if digest[0] == "0" else "0") + digest[1:]
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": args.event,
        "X-GitHub-Delivery": args.delivery_id,
        "X-Hub-Signature-256": f"sha256={digest}",
    }
    try:
        response = httpx.post(URL, headers=headers, content=body, trust_env=False)
    except httpx.RequestError as exc:
        parser.exit(1, f"Local webhook request failed: {exc}\n")
    print(response.status_code, response.text)


if __name__ == "__main__":
    main()
