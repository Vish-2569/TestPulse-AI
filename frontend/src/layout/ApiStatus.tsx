import { useHealth } from '../api/hooks'

export function ApiStatus() {
  const health = useHealth()
  const state = health.isPending ? 'checking' : health.isError ? 'offline' : 'online'
  const view = {
    checking: { text: 'Checking API…', symbol: '…', className: 'border-slate-200 text-slate-600', dot: 'bg-slate-400' },
    online: { text: 'API online', symbol: '●', className: 'border-green-200 text-green-800', dot: 'bg-green-600' },
    offline: { text: 'API offline', symbol: '✕', className: 'border-red-200 text-red-800', dot: 'bg-red-600' },
  }[state]

  return (
    <p
      role="status"
      aria-live="polite"
      title={health.data ? `API version ${health.data.version}` : undefined}
      className={`inline-flex shrink-0 items-center gap-2 rounded-full border bg-white px-3 py-1 text-xs font-medium ${view.className}`}
    >
      <span aria-hidden="true" className={`size-2 rounded-full ${view.dot}`} />
      {view.text}
    </p>
  )
}
