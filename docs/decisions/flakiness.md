# Separate the flaky label from the ranking score

**Context.** A consistently broken test can have a high failure rate without being flaky. A test can also pass and fail on the same code across variants.

**Decision.** Use recent default-branch results. Ignore skips. Treat a run as failed if any variant fails. Count commits with both outcomes separately. A mixed commit qualifies as flaky. Otherwise the test must meet the minimum history, failure, flip count and flip rate checks together. If neither condition holds, check for a failing streak, insufficient data and then stability, in that order.

For ranking, let $m$ count mixed commits and $r$ be the fraction of adjacent run outcomes that changed. With no adjacent pair, use zero for ranking. Stable tests score zero. For other states the [scorer](../../backend/app/services/flaky.py) uses:

```math
\mathrm{score}=\operatorname{round}\left(0.6\min(1,m/2)+0.4\min(1,r/0.5),3\right)
```

Classification uses the unrounded rate. Ranking uses the rate rounded to four decimal places. The score gives more weight to mixed commits and caps each contribution.

**Alternatives considered.** Failure rate alone ranks persistent regressions highly. Looking only at reruns misses flips across consecutive commits.

**Consequences.** The dashboard can show the underlying evidence. The score is not a probability. A platform-specific bug can produce mixed outcomes even if each platform is consistent.

**Source check.** Run from the repository root in PowerShell:

```powershell
Get-Content backend/app/services/flaky.py | Select-String 'exact_flip_rate =|round\(exact_flip_rate|score = round|score = 0.0' | ForEach-Object { $_.Line.Trim() }
```

```python
exact_flip_rate = flips / (runs - 1) if runs >= 2 else None
flip_rate=None if exact_flip_rate is None else round(exact_flip_rate, 4),
score = 0.0
score = round(0.6 * min(1, same_commit / 2) + 0.4 * min(1, (flip_rate or 0) / 0.5), 3)
```
