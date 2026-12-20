export type Status = 'passing' | 'failing' | 'flaky' | 'unknown'

// Every status has a text label and a symbol, so it never depends on colour alone.
const STYLES: Record<Status, { label: string; symbol: string; className: string }> = {
  passing: { label: 'Passing', symbol: '✓', className: 'border-green-200 bg-green-50 text-green-800' },
  failing: { label: 'Failing', symbol: '✕', className: 'border-red-200 bg-red-50 text-red-800' },
  flaky: { label: 'Flaky', symbol: '~', className: 'border-amber-200 bg-amber-50 text-amber-900' },
  unknown: { label: 'Unknown', symbol: '?', className: 'border-slate-200 bg-slate-50 text-slate-700' },
}

/** label overrides the default text, e.g. "In progress" or "Cancelled" for an unknown result. */
export function StatusBadge({ status, label }: { status: Status; label?: string }) {
  const style = STYLES[status]
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${style.className}`}
    >
      <span aria-hidden="true">{style.symbol}</span>
      {label ?? style.label}
    </span>
  )
}
