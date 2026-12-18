from fastapi import FastAPI

from app.routers import repos

app = FastAPI(title="TestPulse API", version="0.1.0")
app.include_router(repos.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": app.version}
