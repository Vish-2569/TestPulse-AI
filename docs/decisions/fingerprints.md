# Keep exact groups separate from similarity links

**Context.** A timestamp or runner path can change across runs of the same failure. Conversely, similar missing-module errors can identify different dependencies.

**Decision.** Normalise variable text. Combine the failure kind, test or job identity and normalised signature into a fingerprint. Match that fingerprint within a repository. Use character TF-IDF and DBSCAN separately to suggest related groups.

**Alternatives considered.** Exact raw text splits repeated failures. Grouping by test name alone hides different causes. Using similarity alone could combine unrelated histories.

**Consequences.** Recomputing similarity links does not move occurrences or change resolution status. A changed signature can still split a problem. Normalising too much can hide a useful difference.

[Grouper](../../backend/app/services/failure_grouping.py) · [False matches](../clustering-evaluation.md)
