type GroupStatusBadgeProps = { status: 'open' | 'resolved'; reopenedCount: number }

/** Open, Resolved or Regressed (open again after a resolution); always with a text label. */
export function groupStatusLabel({ status, reopenedCount }: GroupStatusBadgeProps): 'Open' | 'Resolved' | 'Regressed' {
  if (status === 'resolved') return 'Resolved'
  return reopenedCount > 0 ? 'Regressed' : 'Open'
}

const STYLES = {
  Open: { symbol: '●', className: 'border-red-200 bg-red-50 text-red-800' },
  Resolved: { symbol: '✓', className: 'border-green-200 bg-green-50 text-green-800' },
  Regressed: { symbol: '↺', className: 'border-amber-200 bg-amber-50 text-amber-900' },
}

export function GroupStatusBadge(props: GroupStatusBadgeProps) {
  const label = groupStatusLabel(props)
  const style = STYLES[label]
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${style.className}`}>
      <span aria-hidden="true">{style.symbol}</span>
      {label}
    </span>
  )
}
