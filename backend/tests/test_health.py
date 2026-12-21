from fastapi.testclient import TestClient
from sqlalchemy import event

from app.main import app

# Liveness needs no database, so a client without the lifespan or a test database is enough.
plain_client = TestClient(app)


def test_health_is_cheap_and_never_touches_the_database(test_engine):
    statements = []

    def record(*args):
        statements.append(args[2])

    event.listen(test_engine, "before_cursor_execute", record)
    try:
        response = plain_client.get("/api/health")
    finally:
        event.remove(test_engine, "before_cursor_execute", record)
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}
    assert statements == []


def test_unknown_route_returns_404():
    assert plain_client.get("/api/unknown").status_code == 404


def test_swagger_docs_returns_200():
    assert plain_client.get("/docs").status_code == 200


def test_openapi_schema_title():
    response = plain_client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "TestPulse API"
