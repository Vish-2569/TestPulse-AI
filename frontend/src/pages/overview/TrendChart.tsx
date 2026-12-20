import { useId } from 'react'
import type { RepoSummary } from '../../api/client'
import { formatDay } from '../../format'

type TrendDay = RepoSummary['trend'][number]

const HEIGHT = 160
const BAR_GAP = 0.25 // fraction of each day's slot left empty

/** Round up to 1, 2 or 5 × 10^n so the axis shows tidy numbers. */
export function niceMax(value: number): number {
  if (value <= 0) return 1
  const magnitude = 10 ** Math.floor(Math.log10(value))
  return [1, 2, 5, 10].map((step) => step * magnitude).find((candidate) => candidate >= value)!
}

function labelEvery(days: number): number {
  return days <= 7 ? 1 : days <= 14 ? 2 : 5
}

export function describeTrend(trend: TrendDay[], branch: string): string {
  const passed = trend.reduce((sum, day) => sum + day.passed, 0)
  const failed = trend.reduce((sum, day) => sum + day.failed, 0)
  const busiest = trend.reduce((best, day) =>
    day.passed + day.failed > best.passed + best.failed ? day : best,
  )
  const peak = busiest.passed + busiest.failed
  const base = `Completed runs per day on ${branch} over the last ${trend.length} days: ${passed} passed, ${failed} failed.`
  return peak ? `${base} Busiest day ${formatDay(busiest.date)} with ${peak} runs.` : base
}

/**
 * Stacked bars (passed below failed) in plain SVG. The bars stretch to the container width;
 * the axis labels are HTML so they stay readable at any width. Screen readers get the
 * aria-label summary and a visually hidden table with the same numbers.
 */
export function TrendChart({ trend, branch }: { trend: TrendDay[]; branch: string }) {
  const captionId = useId()
  const max = niceMax(Math.max(...trend.map((day) => day.passed + day.failed)))
  const ticks = max % 2 === 0 ? [max, max / 2, 0] : [max, 0]
  const slot = 100 / trend.length
  const barWidth = slot * (1 - BAR_GAP)
  const every = labelEvery(trend.length)
  const scale = (count: number) => (count / max) * HEIGHT

  return (
    <figure className="space-y-3">
      <div className="flex gap-2">
        <div
          aria-hidden="true"
          className="flex w-6 shrink-0 flex-col justify-between text-right text-xs text-slate-500"
          style={{ height: HEIGHT }}
        >
          {ticks.map((tick) => (
            <span key={tick} className="leading-none">
              {tick}
            </span>
          ))}
        </div>
        <div className="min-w-0 flex-1">
          <svg
            role="img"
            aria-label={describeTrend(trend, branch)}
            viewBox={`0 0 100 ${HEIGHT}`}
            preserveAspectRatio="none"
            width="100%"
            height={HEIGHT}
            className="block overflow-visible"
          >
            {ticks.map((tick) => (
              <line
                key={tick}
                x1={0}
                x2={100}
                y1={HEIGHT - scale(tick)}
                y2={HEIGHT - scale(tick)}
                stroke="#e2e8f0"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {trend.map((day, index) => {
              const x = index * slot + (slot - barWidth) / 2
              const passed = scale(day.passed)
              const failed = scale(day.failed)
              return (
                <g key={day.date}>
                  <rect x={x} y={HEIGHT - passed} width={barWidth} height={passed} fill="#16a34a" />
                  <rect x={x} y={HEIGHT - passed - failed} width={barWidth} height={failed} fill="#dc2626" />
                </g>
              )
            })}
          </svg>
          <div aria-hidden="true" className="mt-1 flex text-xs text-slate-500">
            {trend.map((day, index) => (
              <span
                key={day.date}
                // On narrow screens only every other label is shown, so they never collide.
                className={`flex-1 text-center whitespace-nowrap ${index % (every * 2) ? 'max-sm:invisible' : ''}`}
              >
                {index % every === 0 ? formatDay(day.date) : ''}
              </span>
            ))}
          </div>
        </div>
      </div>
      <figcaption id={captionId} className="flex flex-wrap gap-4 text-sm text-slate-700">
        <span className="inline-flex items-center gap-2">
          <span aria-hidden="true" className="size-3 rounded-sm bg-green-600" />
          Passed runs
        </span>
        <span className="inline-flex items-center gap-2">
          <span aria-hidden="true" className="size-3 rounded-sm bg-red-600" />
          Failed runs
        </span>
      </figcaption>
      <table className="sr-only">
        <caption>Completed runs per day on {branch}</caption>
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Passed</th>
            <th scope="col">Failed</th>
          </tr>
        </thead>
        <tbody>
          {trend.map((day) => (
            <tr key={day.date}>
              <th scope="row">{formatDay(day.date)}</th>
              <td>{day.passed}</td>
              <td>{day.failed}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  )
}
