# Clustering evaluation

TestPulse links failure groups that probably share one root cause, such as several different tests all failing because Postgres refused connections.

## Method

1. **`cluster_text`** removes location and frame lines (`tests/x.py:<N>: …`, `File "…", line …`) from each normalised signature. These lines differ between tests even when the cause is the same.
2. **TF-IDF** vectorises the remaining text using character n-grams of 3–5 within word boundaries (`char_wb`), lowercased.
3. **DBSCAN** with cosine distance groups the vectors, with `min_samples = 2`. A label of `-1` means the group is in no cluster.

Code: `backend/app/clustering.py`. Settings: `CLUSTER_EPS` and `CLUSTER_MIN_SAMPLES`.

## Labelled set

`backend/tests/fixtures/clustering/labelled_failures.json` holds 41 hand-labelled, already-normalised signatures, each with a one-line "why".

- **6 clusters (26 items)** in which different tests fail from one cause: Postgres connection refused, payments API 503, inventory read timeout, missing `PAYMENTS_API_KEY`, permission denied on the reports directory, and Redis connection refused.
- **15 single-item labels:**
  - Six deliberate near-misses that must stay apart: `KeyError: 'user_id'` vs `'order_id'`, `ModuleNotFoundError` for `babel` vs `yaml`, and assertions on `Order.total` vs `Order.tax`.
  - Nine unique failures, some deliberately close to a cluster, such as a Postgres duplicate-key error.

## Results

Output of `python -m scripts.evaluate_clustering`. Scores are pairwise: a pair counts as predicted together only when both items share a cluster label other than `-1`.

```
  eps  clusters  precision  recall      f1     ARI
 0.10         6      0.938   0.333   0.492   0.477
 0.15         5      0.962   0.556   0.704   0.692
 0.20         8      0.944   0.756   0.840   0.831
 0.25         8      0.953   0.911   0.932   0.928
 0.30         8      0.957   1.000   0.978   0.977  <- best F1
 0.35         8      0.957   1.000   0.978   0.977
 0.40         9      0.938   1.000   0.968   0.966
 0.45         9      0.938   1.000   0.968   0.966
 0.50         8      0.714   1.000   0.833   0.822
 0.55         8      0.714   1.000   0.833   0.822
 0.60         8      0.714   1.000   0.833   0.822
```

**Chosen eps: 0.30.** It has the best F1, and when eps values tie the smaller one wins because it is more conservative. Here 0.30 ties with 0.35.

**At eps 0.30:** precision 0.957 (45 of 47 predicted pairs are correct), recall 1.000, F1 0.978, adjusted Rand index 0.977. For the Rand index, each unclustered item counts as its own cluster.

## Known limitation

Messages that differ by a single identifier look almost the same to character n-grams. At eps 0.30, the two false merges are:

- `ModuleNotFoundError: No module named 'babel'` and `… 'yaml'`
- `assert <N> == <N>` / `+ where <N> = <shop.orders.Order object at <ADDR>>.total` and the same lines ending in `.tax`

No eps separates them while still finding every real cluster. At 0.40 `KeyError: 'user_id'` and `'order_id'` also merge, and at 0.50 the Postgres and Redis clusters merge.

## Why the impact is limited

Clustering only sets `cluster_id` to link related groups. It never merges, rewrites or deletes groups or their occurrences. A false link is a misleading hint for a person to check, not lost data, and the next recluster recomputes every link from scratch.

## Caveats

- **Small and synthetic:** 41 hand-written items cannot represent real CI failures fully.
- **Optimistic:** eps was tuned and scored on the same set. Expect lower scores on unseen data.

## Possible improvement

Give quoted identifiers (`'babel'`, `'user_id'`) and attribute names (`.total`, `.tax`) extra weight. For example, add them as separate whole-word features alongside the character n-grams, so a single differing name pushes signatures apart. Re-run the evaluation before changing `CLUSTER_EPS`.
