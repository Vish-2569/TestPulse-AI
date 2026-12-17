from app.db import Base
from app.models import Repository


def test_repositories_metadata():
    table = Base.metadata.tables["repositories"]
    assert table is Repository.__table__
    assert set(table.columns.keys()) == {
        "id",
        "github_id",
        "owner",
        "name",
        "default_branch",
        "token_enc",
        "webhook_secret_enc",
        "connected_at",
    }
    assert table.c.github_id.unique is True
