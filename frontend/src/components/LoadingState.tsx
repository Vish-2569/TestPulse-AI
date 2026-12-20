type LoadingStateProps = {
  /** Announced to screen readers; the skeleton itself is decorative. */
  label?: string
  rows?: number
}

export function LoadingState({ label = 'Loading…', rows = 3 }: LoadingStateProps) {
  return (
    <div role="status" aria-live="polite" className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="space-y-3 motion-safe:animate-pulse">
        <div className="h-4 w-1/3 rounded bg-slate-200" />
        {Array.from({ length: rows }, (_, index) => (
          <div key={index} className="h-3 rounded bg-slate-100" style={{ width: `${90 - index * 15}%` }} />
        ))}
      </div>
    </div>
  )
}
