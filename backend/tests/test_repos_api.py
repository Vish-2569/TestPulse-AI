from sqlalchemy import func, select, update

from app.models import Repository

REPO = {"owner": "Vish-2569", "name": "testpulse-demo"}
URL = "/api/repos"


def test_connect_new_repo(client):
    response = client.post(URL, json=REPO)
    assert response.status_code == 201
    data = response.json()
    assert data["github_id"] == 123456789
    assert data["owner"] == REPO["owner"]
    assert data["name"] == REPO["name"]
    assert data["default_branch"] == "main"
    assert data["id"] > 0
    assert data["connected_at"]


def test_reconnect_refreshes_metadata_without_duplicate(client, clean_db):
    first = client.post(URL, json=REPO)
    assert first.status_code == 201
    with clean_db.begin() as connection:
        connection.execute(
            update(Repository).values(owner="old-owner", name="old-name", default_branch="old")
        )

    second = client.post(URL, json=REPO)
    assert second.status_code == 200
    assert second.json() == first.json()
    with clean_db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Repository)) == 1


def test_unknown_github_repo(client):
    response = client.post(URL, json={**REPO, "name": "unknown"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Repository not found or the token has no access to it"}


def test_invalid_owner_skips_github(client, fake_github):
    response = client.post(URL, json={**REPO, "owner": "bad owner!"})
    assert response.status_code == 422
    assert fake_github.calls == 0


def test_list_connected_repos(client):
    connected = client.post(URL, json=REPO).json()
    response = client.get(URL)
    assert response.status_code == 200
    assert response.json() == [connected]


def test_get_missing_repo(client):
    response = client.get(f"{URL}/999999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Repository not connected"}


def test_delete_repo(client):
    repo_id = client.post(URL, json=REPO).json()["id"]
    response = client.delete(f"{URL}/{repo_id}")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get(f"{URL}/{repo_id}").status_code == 404
    assert client.delete(f"{URL}/{repo_id}").status_code == 404


def test_repo_responses_never_include_secrets(client, clean_db):
    created = client.post(URL, json=REPO)
    repo_id = created.json()["id"]
    with clean_db.begin() as connection:
        connection.execute(
            update(Repository).values(token_enc="fake-token", webhook_secret_enc="fake-secret")
        )

    reconnected = client.post(URL, json=REPO)
    detail = client.get(f"{URL}/{repo_id}")
    listing = client.get(URL)
    assert detail.status_code == 200
    for data in (created.json(), reconnected.json(), detail.json(), listing.json()[0]):
        assert set(data) == {"id", "github_id", "owner", "name", "default_branch", "connected_at"}
