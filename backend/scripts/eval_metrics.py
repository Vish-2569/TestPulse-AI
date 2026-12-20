"""Pure metric functions for the categorisation evaluation (no I/O, no AI).

Correctness is lenient by default: a prediction is correct when it is in the item's
"acceptable" list. Strict correctness requires the primary expected_category. A missing
prediction (None, e.g. a rejected AI answer) is always wrong.

Per-category precision/recall/F1 and the confusion matrix use the *effective* expected label:
the prediction itself when it is acceptable, otherwise the primary expected_category. So an
ambiguous item answered with its second acceptable category is a true positive for that
category, consistent with lenient accuracy.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

NONE_LABEL = "(none)"
BUCKETS = ("<0.7", "0.7-0.9", ">=0.9")


@dataclass(frozen=True)
class Scored:
    expected: str
    acceptable: tuple[str, ...]
    predicted: str | None

    @property
    def lenient(self) -> bool:
        return self.predicted is not None and self.predicted in self.acceptable

    @property
    def strict(self) -> bool:
        return self.predicted is not None and self.predicted == self.expected

    @property
    def effective_expected(self) -> str:
        return self.predicted if self.lenient else self.expected


def _ratio(hits: int, total: int) -> float | None:
    return hits / total if total else None


def accuracy(rows: Sequence[Scored]) -> dict:
    return {
        "n": len(rows),
        "lenient_correct": sum(row.lenient for row in rows),
        "strict_correct": sum(row.strict for row in rows),
        "lenient": _ratio(sum(row.lenient for row in rows), len(rows)),
        "strict": _ratio(sum(row.strict for row in rows), len(rows)),
    }


def per_category(rows: Sequence[Scored], categories: Iterable[str]) -> dict:
    """Precision, recall and F1 per category; macro F1 over categories seen in data or output.

    Undefined precision or recall (no predictions or no support) is reported as None and
    counts as 0 inside F1, as sklearn does with zero_division=0.
    """
    result = {}
    for category in categories:
        tp = sum(row.predicted == category and row.lenient for row in rows)
        predicted = sum(row.predicted == category for row in rows)
        support = sum(row.effective_expected == category for row in rows)
        precision = _ratio(tp, predicted)
        recall = _ratio(tp, support)
        p, r = precision or 0.0, recall or 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        result[category] = {
            "support": support,
            "predicted": predicted,
            "tp": tp,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
    present = [scores for scores in result.values() if scores["support"] or scores["predicted"]]
    macro = sum(scores["f1"] for scores in present) / len(present) if present else None
    return {"categories": result, "macro_f1": macro}


def confusion_matrix(rows: Sequence[Scored], labels: Sequence[str]) -> dict[str, dict[str, int]]:
    """counts[expected][predicted]; a missing prediction is the column NONE_LABEL."""
    columns = [*labels, NONE_LABEL]
    matrix = {label: dict.fromkeys(columns, 0) for label in labels}
    for row in rows:
        matrix[row.effective_expected][row.predicted or NONE_LABEL] += 1
    return matrix


def confidence_bucket(confidence: float) -> str:
    if confidence < 0.7:
        return BUCKETS[0]
    return BUCKETS[1] if confidence < 0.9 else BUCKETS[2]


def accuracy_by_bucket(rows: Sequence[tuple[Scored, float | None]]) -> dict[str, dict]:
    """Lenient/strict accuracy per model_confidence bucket; rows without confidence are skipped."""
    grouped: dict[str, list[Scored]] = {bucket: [] for bucket in BUCKETS}
    for scored, confidence in rows:
        if confidence is not None:
            grouped[confidence_bucket(confidence)].append(scored)
    return {bucket: accuracy(items) for bucket, items in grouped.items()}


def agreement(pairs: Sequence[tuple[Scored, Scored]]) -> dict:
    """Compare two systems on the same items, e.g. (rules, ai). Both need a prediction."""
    usable = [(a, b) for a, b in pairs if a.predicted is not None and b.predicted is not None]
    agree = [(a, b) for a, b in usable if a.predicted == b.predicted]
    disagree = [(a, b) for a, b in usable if a.predicted != b.predicted]

    def side(group: list[tuple[Scored, Scored]], index: int) -> dict:
        return accuracy([pair[index] for pair in group])

    return {
        "n": len(usable),
        "agree": len(agree),
        "rate": _ratio(len(agree), len(usable)),
        "when_agree": side(agree, 0),
        "when_disagree": {"first": side(disagree, 0), "second": side(disagree, 1)},
    }


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (numpy's default); q in [0, 100]."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)
