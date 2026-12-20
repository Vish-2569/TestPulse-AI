"""Cluster near-duplicate failure signatures. Pure functions only."""

from itertools import combinations

from sklearn.cluster import DBSCAN
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import adjusted_rand_score

from app.normalise import is_location_line

NOISE = -1


def cluster_text(signature: str) -> str:
    """The signature without location and frame lines, which differ between tests."""
    kept = [line for line in signature.splitlines() if line.strip() and not is_location_line(line)]
    return "\n".join(kept) if kept else signature


def cluster_signatures(signatures: list[str], eps: float, min_samples: int = 2) -> list[int]:
    """Return one DBSCAN label per signature; -1 means the signature is in no cluster."""
    if len(signatures) < 2:
        return [NOISE] * len(signatures)
    vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), lowercase=True)
    try:
        matrix = vectorizer.fit_transform([cluster_text(signature) for signature in signatures])
    except ValueError:
        # Every text was empty, so there is nothing to compare.
        return [NOISE] * len(signatures)
    labels = DBSCAN(metric="cosine", eps=eps, min_samples=min_samples).fit_predict(matrix)
    return [int(label) for label in labels]


def pairwise_scores(true_labels: list, predicted_labels: list[int]) -> dict[str, float]:
    """Pairwise precision, recall and F1, plus the adjusted Rand index.

    A pair is predicted together only when both items share a label other than -1.
    For the Rand index each unclustered item counts as its own singleton cluster.
    """
    if len(true_labels) != len(predicted_labels):
        raise ValueError("true_labels and predicted_labels must have the same length")
    true_positive = false_positive = false_negative = 0
    for first, second in combinations(range(len(true_labels)), 2):
        actual = true_labels[first] == true_labels[second]
        predicted = predicted_labels[first] == predicted_labels[second] != NOISE
        true_positive += actual and predicted
        false_positive += predicted and not actual
        false_negative += actual and not predicted
    precision = (
        true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    )
    recall = (
        true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    )
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    singletons = [
        f"noise-{index}" if label == NOISE else f"cluster-{label}"
        for index, label in enumerate(predicted_labels)
    ]
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "adjusted_rand_index": float(adjusted_rand_score(true_labels, singletons)),
    }
