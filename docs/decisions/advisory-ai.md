# Keep AI advisory and save rules first

**Context.** A model can cite a real error and still guess the wrong cause. It can also be unavailable when a reviewer opens a failure.

**Decision.** Commit a rules category first. When enabled, ask Gemini for a structured explanation from a redacted excerpt. Check the answer and its cited lines. Show verified answers and flag weak ones. Use rules if no usable answer exists. Cache by group, source, model and version.

**Alternatives considered.** Rules alone give predictable categories but less explanation. A model-only path leaves a gap during outages. Accepting model confidence as proof would not catch unsupported claims.

**Consequences.** Readers can compare the suggestion with the evidence. Validation checks grounding, not correctness. A human still decides whether to act. A cached answer can reflect an earlier occurrence.

[Validation](../../backend/app/ai/validate.py) · [Evaluation](../ai-evaluation.md)
