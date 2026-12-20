"""The labelled categorisation dataset stays valid. Loads data only; runs no classifier."""

import copy

import pytest

from scripts import eval_dataset_report as dataset_report


@pytest.fixture(scope="module")
def document() -> dict:
    return dataset_report.load()


def test_dataset_is_valid(document):
    assert dataset_report.validate(document) == []
    assert 40 <= len(document["items"]) <= 60


def test_dataset_covers_every_category_and_origin(document):
    items = document["items"]
    assert {item["expected_category"] for item in items} == set(dataset_report.CATEGORIES)
    assert {item["origin"] for item in items} == {"real", "curated"}
    assert any(item["ambiguous"] for item in items)
    flaky = [item for item in items if item["expected_category"] == "suspected_flaky"]
    assert {item["flaky_state"] for item in flaky} == {"flaky", None}


def broken(document: dict, **changes) -> dict:
    changed = copy.deepcopy(document)
    changed["items"][0].update(changes)
    return changed


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"expected_category": "slow"}, "schema: items.0.expected_category"),
        ({"acceptable": ["timeout"]}, "expected_category is not in acceptable"),
        ({"excerpt": ["", "  "]}, "excerpt is empty"),
        ({"ambiguous": True}, "ambiguous must be true exactly when"),
        ({"note": "two\nlines"}, "schema: items.0.note"),
        ({"surprise": 1}, "schema: items.0.surprise"),
        ({"excerpt": ["token ghp_" + "A" * 36]}, "secret-like string"),
    ],
)
def test_validation_catches_mistakes(document, changes, message):
    errors = dataset_report.validate(broken(document, **changes))
    assert any(message in error for error in errors), errors


def test_duplicate_ids_are_rejected(document):
    changed = copy.deepcopy(document)
    changed["items"][1]["id"] = changed["items"][0]["id"]
    assert any("duplicate id" in error for error in dataset_report.validate(changed))


def test_report_lists_every_item_and_counts(document, capsys):
    dataset_report.main([])
    out = capsys.readouterr().out
    for item in document["items"]:
        assert item["id"] in out
    assert "per category: test_assertion=" in out and "per origin: real=" in out
    assert out.rstrip().endswith("failures_v1.json: valid")
