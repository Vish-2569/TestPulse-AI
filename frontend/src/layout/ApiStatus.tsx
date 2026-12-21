import { useReady } from '../api/hooks'
import { readinessProblems } from './readiness'

type State = 'checking' | 'online' | 'degraded' | 'not_ready' | 'offline'

const VIEWS: Record<State, { text: string; className: string; dot: string }> = {
  checking: { text: 'Checking API…', className: 'border-slate-200 text-slate-600', dot: 'bg-slate-400' },
  online: { text: 'API online', className: 'border-green-200 text-green-800', dot: 'bg-green-600' },
  degraded: { text: 'API degraded', className: 'border-amber-300 text-amber-900', dot: 'bg-amber-500' },
  not_ready: { text: 'API not ready', className: 'border-red-200 text-red-800', dot: 'bg-red-600' },
  offline: { text: 'API offline', className: 'border-red-200 text-red-800', dot: 'bg-red-600' },
}

/**
 * Online (status ok), degraded (serving, but the worker is not checking in), not ready (503: database
 * unreachable or schema outdated) or offline (no answer). The tooltip says what is wrong.
 */
export function ApiStatus() {
  const ready = useReady()
  const state: State = ready.isPending
    ? 'checking'
    : ready.isError
      ? 'offline'
      : ready.data.status === 'ok'
        ? 'online'
        : ready.data.status
  const problems = (state === 'degraded' || state === 'not_ready') && ready.data ? readinessProblems(ready.data) : []
  const view = VIEWS[state]
  return (
    <p
      role="status"
      aria-live="polite"
      title={problems.length ? problems.join('\n') : undefined}
      className={`inline-flex shrink-0 items-center gap-2 rounded-full border bg-white px-3 py-1 text-xs font-medium ${view.className}`}
    >
      <span aria-hidden="true" className={`size-2 rounded-full ${view.dot}`} />
      {view.text}
      {problems.length > 0 && <span className="sr-only">: {problems.join('; ')}</span>}
    </p>
  )
}
