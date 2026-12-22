# Keep background work in PostgreSQL

**Context.** A webhook can arrive more than once. Fetching artifacts during the request would make delivery depend on GitHub latency.

**Decision.** Insert the delivery record and request a sync in the same database transaction. Workers claim due rows with `FOR UPDATE SKIP LOCKED`. They commit the claim before doing the work.

**Alternatives considered.** An in-process task can disappear on restart. Redis with Celery offers scheduling and monitoring, but adds a service and a separate write after committing the delivery.

**Consequences.** There is no separate broker to operate. Queue traffic competes with dashboard queries. The application owns backoff, stale claim recovery and deduplication. A handler may run again, so its writes must tolerate replay.

[Queue implementation](../../backend/app/queue.py) · [Recovery](../architecture.md#queue-and-recovery)
