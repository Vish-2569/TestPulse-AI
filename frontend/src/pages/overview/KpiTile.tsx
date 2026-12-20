import { useId, type ReactNode } from 'react'
import { InfoToggle } from '../../components/InfoToggle'

type KpiTileProps = {
  title: string
  /** null shows "—" and "No data yet". */
  value: string | null
  detail?: ReactNode
  /** Exactly how the number is calculated, shown behind the "?" toggle. */
  explanation: string
}

export function KpiTile({ title, value, detail, explanation }: KpiTileProps) {
  const titleId = useId()
  return (
    <section aria-labelledby={titleId} className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2">
        <h2 id={titleId} className="text-sm font-medium text-slate-600">
          {title}
        </h2>
        <InfoToggle label={`How is “${title}” calculated?`}>{explanation}</InfoToggle>
      </div>
      <p className="mt-2 text-3xl font-semibold tracking-tight text-slate-900">{value ?? '—'}</p>
      <p className="mt-1 text-sm text-slate-600">{value === null ? 'No data yet' : detail}</p>
    </section>
  )
}
