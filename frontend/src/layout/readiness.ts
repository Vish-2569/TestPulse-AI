import type { Ready } from '../api/client'
import { formatTimeAgo } from '../format'

/** What keeps the API from being ready, in plain words (empty when ready). */
export function readinessProblems(ready: Ready): string[] {
  const { database, schema, worker } = ready.checks
  const problems: string[] = []
  if (database === 'unreachable') problems.push('Database unreachable')
  if (schema === 'outdated') problems.push('Database schema out of date (run: alembic upgrade head)')
  if (worker.status === 'stale') problems.push(`Background worker last seen ${formatTimeAgo(worker.last_seen_at)}`)
  if (worker.status === 'never_seen') problems.push('Background worker has never checked in')
  return problems
}
