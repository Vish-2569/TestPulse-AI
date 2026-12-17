from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_200():
    assert client.get("/api/health").status_code == 200


def test_health_response_json():
    response = client.get("/api/health")
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_unknown_route_returns_404():
    assert client.get("/api/unknown").status_code == 404


def test_swagger_docs_returns_200():
    assert client.get("/docs").status_code == 200


def test_openapi_schema_title():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "TestPulse API"
