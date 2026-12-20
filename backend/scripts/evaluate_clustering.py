"""Evaluate clustering on the labelled set with `python -m scripts.evaluate_clustering`."""

import json
from pathlib import Path

from app.clustering import NOISE, cluster_signatures, pairwise_scores
from app.config import get_settings

DATASET = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "clustering"
    / "labelled_failures.json"
)
EPS_VALUES = [round(0.10 + 0.05 * step, 2) for step in range(11)]


def load_dataset(path: Path = DATASET) -> tuple[list[str], list[str]]:
    failures = json.loads(path.read_text(encoding="utf-8"))["failures"]
    return [item["signature"] for item in failures], [item["label"] for item in failures]


def evaluate(eps_values: list[float] = EPS_VALUES) -> list[dict]:
    signatures, labels = load_dataset()
    rows = []
    for eps in eps_values:
        predicted = cluster_signatures(
            signatures, eps=eps, min_samples=get_settings().CLUSTER_MIN_SAMPLES
        )
        clusters = len({label for label in predicted if label != NOISE})
        rows.append({"eps": eps, "clusters": clusters, **pairwise_scores(labels, predicted)})
    return rows


def best_row(rows: list[dict]) -> dict:
    # Highest F1; on a tie the smaller, more conservative eps wins.
    return max(rows, key=lambda row: (round(row["f1"], 6), -row["eps"]))


def main() -> None:
    rows = evaluate()
    best = best_row(rows)
    print(f"{'eps':>5}  {'clusters':>8}  {'precision':>9}  {'recall':>6}  {'f1':>6}  {'ARI':>6}")
    for row in rows:
        marker = "  <- best F1" if row is best else ""
        print(
            f"{row['eps']:>5.2f}  {row['clusters']:>8}  {row['precision']:>9.3f}  "
            f"{row['recall']:>6.3f}  {row['f1']:>6.3f}  {row['adjusted_rand_index']:>6.3f}{marker}"
        )


if __name__ == "__main__":
    main()
