from fastapi import FastAPI

from app.routers import failure_groups, flaky, jobs, repos, runs, tests, webhooks

app = FastAPI(title="TestPulse API", version="0.1.0")
app.include_router(repos.router)
app.include_router(runs.router)
app.include_router(jobs.router)
app.include_router(flaky.router)
app.include_router(failure_groups.router)
app.include_router(tests.router)
app.include_router(webhooks.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": app.version}
