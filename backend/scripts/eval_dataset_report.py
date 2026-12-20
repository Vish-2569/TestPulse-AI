"""Validate the labelled categorisation dataset and print a review table.

Run with `python -m scripts.eval_dataset_report [path]`. Exits with status 1 if the file is invalid.
This only checks and summarises the labels; it does not run any classifier.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from app.ai.schema import Category
from app.redaction import redact

DATASET = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "eval" / "failures_v1.json"
CATEGORIES: tuple[str, ...] = get_args(Category)
CURATED_LINES = (5, 30)
_ID = re.compile(r"^(real|cur)-[a-z0-9]+(?:-[a-z0-9]+)*$")
# Only for the review column: the first line that looks like an error to a human reader.
_ERROR_LOOKING = re.compile(
    r"\b[A-Z]\w*(?:Error|Exception)\b|\bassert\b|\b(?:FAILED|ERROR|FAIL|Failed|Killed)\b"
    r"|(?i:\berror\b|\bfatal\b|denied|bad credentials|unauthorized|forbidden|timed out|exceeded"
    r"|not found|cannot|could not|no space)"
)


class EvalItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    origin: Literal["real", "curated"]
    excerpt_source: Literal["junit", "log"]
    test_name: str | None
    error_message: str
    excerpt: list[str]
    flaky_state: Literal["flaky"] | None
    expected_category: Category
    acceptable: list[Category]
    ambiguous: bool
    note: str

    @field_validator("error_message", "note")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if not value.strip() or "\n" in value:
            raise ValueError("must be one non-empty line")
        return value


class EvalDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: str
    description: str
    items: list[EvalItem]


def _item_errors(item: EvalItem) -> list[str]:
    errors = []
    if not _ID.match(item.id):
        errors.append("id must be kebab-case starting with real- or cur-")
    elif item.id.startswith("real-") != (item.origin == "real"):
        errors.append("id prefix does not match origin")
    if not any(line.strip() for line in item.excerpt):
        errors.append("excerpt is empty")
    if any("\n" in line for line in item.excerpt):
        errors.append("excerpt entries must be single lines")
    low, high = CURATED_LINES
    if item.origin == "curated" and not low <= len(item.excerpt) <= high:
        errors.append(f"curated excerpt has {len(item.excerpt)} lines, expected {low}-{high}")
    if item.expected_category not in item.acceptable:
        errors.append("expected_category is not in acceptable")
    elif item.acceptable[0] != item.expected_category:
        errors.append("acceptable must list expected_category first")
    if len(set(item.acceptable)) != len(item.acceptable):
        errors.append("acceptable has duplicates")
    if item.ambiguous != (len(item.acceptable) > 1):
        errors.append("ambiguous must be true exactly when acceptable has more than one category")
    texts = [item.error_message, item.test_name or "", item.note, *item.excerpt]
    if any(redact(text).text != text for text in texts):
        errors.append("contains a secret-like string or personal data (redaction would change it)")
    return errors


def validate(document: object) -> list[str]:
    """Return every problem found; an empty list means the dataset is valid."""
    try:
        dataset = EvalDataset.model_validate(document)
    except ValidationError as exc:
        return [
            f"schema: {'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()
        ]
    errors = []
    if not dataset.items:
        errors.append("dataset has no items")
    seen: set[str] = set()
    for item in dataset.items:
        if item.id in seen:
            errors.append(f"{item.id}: duplicate id")
        seen.add(item.id)
        errors.extend(f"{item.id}: {error}" for error in _item_errors(item))
    return errors


def load(path: Path = DATASET) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def first_error_line(excerpt: list[str], limit: int = 90) -> str:
    line = next((line for line in excerpt if _ERROR_LOOKING.search(line)), None)
    line = " ".join((line or next((x for x in excerpt if x.strip()), "")).split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def report(document: dict) -> str:
    items = [EvalItem.model_validate(item) for item in document["items"]]
    header = ("id", "origin", "expected", "acceptable", "amb", "flaky", "first error line", "note")
    rows = [
        (
            item.id,
            item.origin,
            item.expected_category,
            ",".join(item.acceptable),
            "yes" if item.ambiguous else "-",
            item.flaky_state or "-",
            first_error_line(item.excerpt),
            item.note,
        )
        for item in items
    ]
    # Pad every column except the two free-text ones at the end.
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(6)]
    lines = []
    for row in [header, *rows]:
        padded = [value.ljust(width) for value, width in zip(row, widths, strict=False)]
        lines.append(" | ".join([*padded, *row[6:]]))
    lines.insert(1, "-" * len(lines[0]))

    by_category = Counter(item.expected_category for item in items)
    by_origin = Counter(item.origin for item in items)
    lines.append("")
    lines.append(f"{len(items)} items, {sum(item.ambiguous for item in items)} ambiguous")
    lines.append(
        "per category: "
        + ", ".join(f"{category}={by_category[category]}" for category in CATEGORIES)
    )
    lines.append(
        "per origin: " + ", ".join(f"{key}={by_origin[key]}" for key in ("real", "curated"))
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=DATASET)
    args = parser.parse_args(argv)
    document = load(args.path)
    errors = validate(document)
    if errors:
        print(f"{args.path} is invalid:", *errors, sep="\n  ")
        sys.exit(1)
    print(report(document))
    print(f"{args.path.name}: valid")


if __name__ == "__main__":
    main()
