# Test GitHub webhooks locally

Set a strong `WEBHOOK_SECRET` in the project-root `.env` before starting the API. Open three PowerShell terminals at the project root.

## 1. Start TestPulse

**Terminal 1 — database and API**

```powershell
docker compose up -d --wait db
cd backend
.\.venv\Scripts\python -m alembic upgrade head
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — worker**

```powershell
cd backend
.\.venv\Scripts\python -m app.worker
```

Connect the test repository via `POST /api/repos` in [Swagger UI](http://127.0.0.1:8000/docs) if it isn't already connected.

## 2. Open a temporary tunnel

**Terminal 3**

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Copy the printed `https://…trycloudflare.com` URL. **The tunnel exposes the entire API, which has no authentication yet.** Stop it with **Ctrl+C** as soon as testing ends.

## 3. Register the webhook

In the GitHub repository, open **Settings → Webhooks → Add webhook**.

- **Payload URL:** `<tunnel>/api/webhooks/github` (replace `<tunnel>` with the HTTPS URL).
- **Content type:** `application/json`.
- **Secret:** the exact value of `WEBHOOK_SECRET`.
- **Let me select individual events:** select only **Workflow runs** and **Workflow jobs**. Deselect **Push**.

Leave **Active** checked and click **Add webhook**.

## 4. Verify and redeliver

Open the webhook's **Recent Deliveries** and expand a delivery to inspect its **Response**.

- **Ping:** GitHub sends it automatically. Expect `200 {"status":"pong"}`.
- **Completed workflow:** run a GitHub Actions workflow. Expect `202` with `status: queued` and a `job_id`. Check the worker log or `GET /api/jobs/{job_id}`.
- **Failed delivery:** fix the problem, open the failed delivery, click **Redeliver**, and confirm. Check the new response.
- **Duplicate check:** redeliver a successful delivery. GitHub reuses its delivery ID, so expect `200 {"status":"duplicate"}` and no extra job.

**Keep the laptop awake.** Sleep breaks the tunnel, and every restart changes its URL. Update the webhook's **Payload URL** with the new address before redelivering missed events.
