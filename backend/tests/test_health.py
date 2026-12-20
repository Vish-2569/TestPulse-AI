from fastapi.testclient import TestClient

from app.main import app

# Health reads the schema revision, so it uses the test database through the client fixture.
plain_client = TestClient(app)


def test_health_returns_200(client):
    assert client.get("/api/health").status_code == 200


def test_health_response_json(client):
    response = client.get("/api/health")
    assert response.json() == {"status": "ok", "version": "0.1.0", "schema": "ok"}


def test_unknown_route_returns_404():
    assert plain_client.get("/api/unknown").status_code == 404


def test_swagger_docs_returns_200():
    assert plain_client.get("/docs").status_code == 200


def test_openapi_schema_title():
    response = plain_client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "TestPulse API"
