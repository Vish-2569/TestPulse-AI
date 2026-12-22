# How TestPulse processes a workflow run

A webhook tells TestPulse **when to look**. GitHub supplies the run data. PostgreSQL stores the work still to do and the results already available. The dashboard reads those results without waiting for GitHub or Gemini.

See the [system diagram](../README.md#architecture) and the [operational checks](operations.md).

## Components

| Component | Responsibility |
| --- | --- |
| Caddy and nginx | In production, Caddy terminates HTTPS. nginx serves the React build and forwards API requests. Local Compose starts at nginx. |
| React dashboard | Shows repository trends, failure groups, test histories and run verdicts. TanStack Query fetches API data. |
| FastAPI | Verifies webhook deliveries, handles admin actions, queues work and serves read queries. |
| PostgreSQL | Stores GitHub data, evidence, derived results, queue state and worker heartbeats. Alembic applies schema changes before the API and worker start. |
| Python worker | Polls for due jobs, reconciles connected repositories, downloads artifacts, scores tests and groups failures. |
| Gemini, optional | Suggests a category, explanation and next step from a redacted excerpt. The worker validates the response. |

## Follow a failed run

Suppose an inventory test passes in one environment but times out in another on the same commit. Here is how that turns into a dashboard entry.

1. **Receive the event.** The [webhook handler](../backend/app/routers/webhooks.py) checks the signature over the raw request body. It records the delivery ID. A completed `workflow_run` or `workflow_job` for a connected repository requests a `sync_repo` job. The API acknowledges the delivery without downloading logs.
2. **Sync the repository.** The [worker](../backend/app/worker.py) fetches workflow attempts and their GitHub jobs. A rerun has its own attempt. The worker queues `ingest_tests` for completed runs that have not been checked. Periodic sync also looks for missed work.
3. **Read the reports.** [Ingestion](../backend/app/services/junit_ingest.py) selects matching artifacts, checks archive contents and parses JUnit XML. Test identity includes the repository, class and test name. The artifact name identifies the variant. Both the passing and failing results survive if they have distinct variant names.
4. **Score the history.** Ingestion on the default branch queues `score_flaky`. The [scorer](../backend/app/services/flaky.py) ignores skipped outcomes. A run counts as failed if any variant fails. Separately, a commit with both outcomes is evidence of flakiness, even within the same run. These are different questions: did the run fail, and did the same code produce different outcomes?
5. **Group the failure.** A failed run queues `group_failures`. The [grouper](../backend/app/services/failure_grouping.py) uses failed test results first. If none exist, it tries failed job logs. It redacts the excerpt, normalises variable text and fingerprints the failure. A matching group gains an occurrence. A run started after a group was resolved can reopen it; older history cannot.
6. **Relate and explain.** New groups trigger `cluster_groups` for the repository and `analyze_group` for each new group. Clustering links similar signatures without combining groups. The [analysis service](../backend/app/services/ai_analysis.py) commits a rules result before attempting Gemini. It checks the cache and daily budget, then validates the answer against the excerpt. It can ask for a correction if budget remains.
7. **Read the result.** The [run report](../backend/app/services/run_reports.py) combines test outcomes and known failure history. If the only failures are known flaky tests, the dashboard suggests a rerun. That is a suggestion, not a guarantee. Other verdicts distinguish new problems from missing test data. Intermediate results can appear while later jobs are still queued.

## Main tables

The [SQLAlchemy models](../backend/app/models.py) define the relationships and uniqueness constraints.

| Tables | What they hold |
| --- | --- |
| `repositories`, `workflow_runs`, `jobs` | Connected projects, workflow attempts and the GitHub jobs within them. `jobs` is not the worker queue. |
| `run_artifacts`, `test_cases`, `test_results` | Download and parsing status, test identity and outcomes per run and variant. |
| `flaky_scores` | The latest classification, score and reasons for each scored test. |
| `failure_groups`, `failures` | Repository-level fingerprints and triage status, plus individual occurrences with evidence. A cluster ID links related groups. |
| `ai_analyses` | Both rules and model results, keyed by group, source, model and prompt or rules version. |
| `webhook_deliveries`, `ingest_jobs`, `worker_heartbeats` | Delivery deduplication, background work and worker liveness. |

## Queue and recovery

- **Enqueue.** Recording a webhook delivery and requesting the sync share a transaction. A repeated delivery ID is ignored. For distinct events, a lock on the parent repository, run or group lets the caller reuse a queued or running job for that target.
- **Claim.** The [queue](../backend/app/queue.py) selects a due job in ID order with `FOR UPDATE SKIP LOCKED`. Another worker can skip a row being claimed. The claimant marks it running, increments the attempt and records the claim time. It commits before the handler runs.
- **Finish or retry.** The worker locks the job again and checks its status and attempt before recording the result. Retryable failures move back to the queue with capped exponential backoff. Exhausted or non-retryable jobs are marked failed. A stale claim can be requeued after a crash.
- **Replay safely.** This is at-least-once processing. A crash can occur after saving data but before marking work done. Uniqueness constraints distinguish run attempts, prevent duplicate failure occurrences and let ingestion update existing results. Processing markers skip completed work. These safeguards do not guarantee that an external request happens only once.

## When a dependency fails

| Failure | What happens | What to check |
| --- | --- | --- |
| Worker stops | Existing results remain readable and new work accumulates. A stale heartbeat degrades readiness without taking a healthy API offline. On restart the worker resumes due jobs, recovers stale claims and reconciles repositories. | Check `/api/ready` for worker status, oldest queued age and failures. Inspect worker logs. |
| GitHub quota runs low | The worker schedules the job for the quota reset without spending an attempt. If GitHub omits the reset time, the client uses a fallback delay. Other due work can proceed. | Check the reset time and queue age. Avoid repeated manual syncs. |
| Gemini is off, unavailable or returns unusable output | The committed rules result remains available. Transient unavailability can retry. Invalid configuration is not retried as a transient error. Budget exhaustion defers work until the next UTC day without spending an attempt. | Check the source and warnings on the group. A weak answer can still be displayed with a warning. A rejected answer is not shown as the diagnosis. |
| Database or schema check fails | The API reports not ready. The queue shares the database, so it cannot accept durable work independently. | Check database health and migration status before restarting the worker. |

## Design decisions

These records describe the current implementation and its trade-offs. The alternatives are comparisons, not claims that each was prototyped.

- [PostgreSQL queue](decisions/postgres-queue.md)
- [Fingerprint grouping and related failures](decisions/fingerprints.md)
- [Flakiness classification and ranking](decisions/flakiness.md)
- [Advisory AI and rules fallback](decisions/advisory-ai.md)
- [Single-admin sessions](decisions/admin-sessions.md)
- [Caddy on a single host](decisions/single-host.md)
- [Isolated browser tests](decisions/browser-tests.md)

## Verification notes

These are excerpts from a local run, not continuously updated CI totals. Commands use the backend virtual environment and installed frontend dependencies. Timing and terminal formatting are omitted.

```text
# From backend/
$ python -m pytest -q
719 passed, 5 deselected
$ python -m pytest -q -m perf
5 passed, 719 deselected

# From frontend/
$ npm run test:ci
Test Files  12 passed (12)
Tests       194 passed (194)
$ npm run e2e
26 passed
```

The evaluation figures come from the checked-in [AI report](ai-evaluation.md) and [clustering report](clustering-evaluation.md). These commands read the recorded results; they do not call a model or rerun the evaluations. From the repository root in PowerShell:

```powershell
Select-String -Path docs/ai-evaluation.md -Pattern '^- Items:|^- Real items|^\| (Rules|AI) \|.*%.*50' | ForEach-Object { ($_.Line -split '\|')[0..2] -join '|' }
Select-String -Path docs/clustering-evaluation.md -Pattern '^\*\*At eps|^- \*\*Small|^- \*\*Optimistic' | ForEach-Object { $_.Line }
```

```text
- Items: 50 (10 real, 40 curated; 8 ambiguous, 42 clear)
- Real items come from 4 distinct real failures; curated items are AI-drafted and human-reviewed.
| Rules | 86.0% (43/50)
| AI | 90.0% (45/50)
**At eps 0.30:** precision 0.957 (45 of 47 predicted pairs are correct), recall 1.000, F1 0.978, adjusted Rand index 0.977. For the Rand index, each unclustered item counts as its own cluster.
- **Small and synthetic:** 41 hand-written items cannot represent real CI failures fully.
- **Optimistic:** eps was tuned and scored on the same set. Expect lower scores on unseen data.
```

The toolchain is taken from [CI](../.github/workflows/ci.yml), not inferred from a developer machine.

```powershell
Select-String -Path .github/workflows/ci.yml -Pattern 'python-version:|node-version:|platforms: linux' | ForEach-Object { $_.Line.Trim() } | Sort-Object -Unique
```

```text
node-version: '24'
platforms: linux/amd64,linux/arm64
python-version: '3.12'
```
