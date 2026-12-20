"""Groups are keyed on normalised signatures, but people see the real message."""

import pytest
from sqlalchemy.orm import Session

from app.services.group_titles import display_title
from tests.db_clock import db_time
from tests.test_failure_grouping import Scenario

DISCOUNT = (
    "assert 4.5 == 6\n"
    " +  where 4.5 = total()\n"
    " +    where total = <shop.cart.Cart object at 0x7e5a36d1ac90>.total"
)


@pytest.mark.parametrize(
    "excerpt,title,expected",
    [
        # A JUnit message stored before numbering existed.
        (DISCOUNT, "assert <N> == <N>", "assert 4.5 == 6"),
        # Rendered, numbered excerpts (the current storage format).
        (
            "    1 | assert 4.5 == 6\n    2 |  +  where 4.5 = total()",
            "assert <N> == <N>",
            "assert 4.5 == 6",
        ),
        # A log excerpt: the pytest "E" prefix is not part of the message.
        (
            "  204 | E   ModuleNotFoundError: No module named 'babel'",
            "ModuleNotFoundError: No module named 'babel'",
            "ModuleNotFoundError: No module named 'babel'",
        ),
        # A generic first line ("collection failure") is skipped; the matching line wins.
        (
            (
                "collection failure\nImportError while importing test module\n"
                "E   ModuleNotFoundError: No module named 'babel'"
            ),
            "ModuleNotFoundError: No module named 'babel'",
            "ModuleNotFoundError: No module named 'babel'",
        ),
        # Nothing matches, or there is no excerpt: keep the stored title.
        ("something else entirely", "assert <N> == <N>", "assert <N> == <N>"),
        (None, "assert <N> == <N>", "assert <N> == <N>"),
        ("", "Job failure", "Job failure"),
    ],
)
def test_display_title(excerpt, title, expected):
    assert display_title(excerpt, title) == expected


def test_display_title_is_capped():
    line = "AssertionError: " + "x" * 300
    assert len(display_title(line, line[:200])) <= 200


@pytest.fixture
def discount_group(clean_db, fake_github):
    with Session(clean_db, expire_on_commit=False) as db:
        scenario = Scenario(db, fake_github)
        run = scenario.run()
        run.created_at = db_time(db)  # inside the overview's window
        scenario.result(run, "test_discount_can_be_changed_or_cleared", "failed", DISCOUNT)
        scenario.process(run)
        (group,) = scenario.groups()
        yield group


def test_discount_group_shows_the_real_message_everywhere(client, discount_group):
    group = discount_group
    # Grouping still keys on the normalised signature.
    assert group.title == "assert <N> == <N>"
    assert group.signature.startswith("assert <N> == <N>")

    listed = client.get(f"/api/repos/{group.repo_id}/failure-groups").json()["items"]
    assert [item["title"] for item in listed] == ["assert 4.5 == 6"]
    detail = client.get(f"/api/failure-groups/{group.id}").json()
    assert detail["title"] == "assert 4.5 == 6"
    # The Signature section keeps the normalised text.
    assert detail["signature"].startswith("assert <N> == <N>")
    patched = client.patch(f"/api/failure-groups/{group.id}", json={"status": "resolved"}).json()
    assert patched["title"] == "assert 4.5 == 6"
    summary = client.get(f"/api/repos/{group.repo_id}/summary", params={"days": 30}).json()
    assert summary["top_failure_groups"] == []  # resolved now; reopen and check the overview
    client.patch(f"/api/failure-groups/{group.id}", json={"status": "open"})
    summary = client.get(f"/api/repos/{group.repo_id}/summary", params={"days": 30}).json()
    assert [item["title"] for item in summary["top_failure_groups"]] == ["assert 4.5 == 6"]
