import { useState } from 'react'
import { useReady } from '../api/hooks'
import { formatTimeAgo } from '../format'

/** Shown while no background worker is checking in; dismissible until the state changes. */
export function WorkerBanner() {
  const ready = useReady()
  const [dismissed, setDismissed] = useState<string | null>(null)
  const worker = ready.data?.checks.worker
  if (!worker || (worker.status !== 'stale' && worker.status !== 'never_seen')) return null
  const key = `${worker.status}:${worker.last_seen_at ?? ''}`
  if (dismissed === key) return null
  const since =
    worker.status === 'stale' && worker.last_seen_at
      ? `hasn't checked in since ${formatTimeAgo(worker.last_seen_at)}`
      : "hasn't checked in yet"
  return (
    <section aria-label="Background worker" className="border-b border-amber-200 bg-amber-50 text-amber-950">
      <div className="mx-auto flex max-w-6xl items-start gap-3 px-4 py-2 text-sm sm:px-6">
        <span aria-hidden="true" className="font-bold">
          !
        </span>
        <p className="min-w-0 flex-1">
          The background worker {since}. Data may be out of date. Start it with:{' '}
          <code className="rounded bg-amber-100 px-1 font-mono text-xs break-all">python -m app.worker</code>
        </p>
        <button
          type="button"
          onClick={() => setDismissed(key)}
          aria-label="Dismiss the worker warning"
          className="shrink-0 rounded px-2 text-amber-950 hover:bg-amber-100"
        >
          <span aria-hidden="true">✕</span>
        </button>
      </div>
    </section>
  )
}
