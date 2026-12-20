import { useLayoutEffect, useRef } from 'react'
import type { TestHistoryItem } from '../../api/client'
import { formatTestDuration } from '../../format'

type Outcome = TestHistoryItem['status']

// Every outcome has a symbol as well as a colour, so colour is never the only signal.
const OUTCOMES: Record<Outcome, { label: string; symbol: string; className: string }> = {
  passed: { label: 'passed', symbol: '✓', className: 'border-green-700 bg-green-600 text-white' },
  failed: { label: 'failed', symbol: '✗', className: 'border-red-800 bg-red-600 text-white' },
  error: { label: 'error', symbol: '✗', className: 'border-red-900 bg-red-800 text-white' },
  skipped: { label: 'skipped', symbol: '–', className: 'border-slate-400 bg-slate-200 text-slate-700' },
}
const LEGEND: Outcome[] = ['passed', 'failed', 'error', 'skipped']

type Column = { runId: number; createdAt: string }

/** "Run #21" (or the GitHub run id when the run number is unknown). */
export function runLabel(item: Pick<TestHistoryItem, 'run_number' | 'github_run_id'>): string {
  return item.run_number == null ? `Run ${item.github_run_id}` : `Run #${item.run_number}`
}

/** "Run #21, commit 847ad27, failed, 0.04 s" — used as the square's accessible name and tooltip. */
export function resultLabel(item: TestHistoryItem): string {
  const parts = [runLabel(item), `commit ${item.short_sha}`, OUTCOMES[item.status].label]
  if (item.duration_ms != null) parts.push(formatTestDuration(item.duration_ms))
  return parts.join(', ')
}

/**
 * Lays the results out as one row per variant and one column per run, oldest run on the left,
 * so the same run lines up across variants.
 */
export function historyLayout(items: TestHistoryItem[]) {
  const columns = new Map<number, Column>()
  const cells = new Map<string, TestHistoryItem>()
  const variants = new Set<string>()
  for (const item of items) {
    if (!columns.has(item.run_id)) columns.set(item.run_id, { runId: item.run_id, createdAt: item.run_created_at })
    variants.add(item.variant)
    const key = `${item.variant}|${item.run_id}`
    // The API answers newest first, so the first result seen for a cell is the latest attempt.
    if (!cells.has(key)) cells.set(key, item)
  }
  const ordered = [...columns.values()].sort(
    (a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.runId - b.runId,
  )
  return {
    columns: ordered,
    variants: [...variants].sort(),
    cell: (variant: string, runId: number) => cells.get(`${variant}|${runId}`),
  }
}

function Square({ item }: { item: TestHistoryItem }) {
  const outcome = OUTCOMES[item.status]
  const label = resultLabel(item)
  return (
    <a
      href={item.html_url}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={label}
      title={label}
      className={`flex size-6 shrink-0 items-center justify-center rounded-sm border text-xs leading-none font-semibold hover:ring-2 hover:ring-indigo-400 ${outcome.className}`}
    >
      <span aria-hidden="true">{outcome.symbol}</span>
    </a>
  )
}

/** The run history: coloured squares with symbols, a legend, and a hidden table for screen readers. */
export function HistoryGrid({ items }: { items: TestHistoryItem[] }) {
  const { columns, variants, cell } = historyLayout(items)
  const scroller = useRef<HTMLDivElement>(null)
  // On narrow screens the grid scrolls sideways; open it at the newest run (the right end).
  useLayoutEffect(() => {
    const element = scroller.current
    if (element) element.scrollLeft = element.scrollWidth
  }, [items])
  return (
    <div className="space-y-3">
      <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
        {LEGEND.map((status) => (
          <li key={status} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className={`flex size-4 items-center justify-center rounded-sm border text-[10px] leading-none font-semibold ${OUTCOMES[status].className}`}
            >
              {OUTCOMES[status].symbol}
            </span>
            {OUTCOMES[status].label[0].toUpperCase() + OUTCOMES[status].label.slice(1)}
          </li>
        ))}
      </ul>
      <div className="flex">
        {/* Labels stay put; only the squares scroll sideways on narrow screens. */}
        <div aria-hidden="true" className="flex shrink-0 flex-col gap-2 border-r border-slate-200 pr-3">
          {variants.map((variant) => (
            <span key={variant} className="font-mono text-xs leading-6 whitespace-nowrap text-slate-700">
              {variant}
            </span>
          ))}
        </div>
        <div ref={scroller} className="min-w-0 overflow-x-auto pb-1 pl-3">
          <div className="inline-flex flex-col gap-2">
            {variants.map((variant) => (
              <div key={variant} role="group" aria-label={`Variant ${variant}`} className="flex gap-1">
                {columns.map((column) => {
                  const item = cell(variant, column.runId)
                  return item ? (
                    <Square key={column.runId} item={item} />
                  ) : (
                    <span
                      key={column.runId}
                      aria-hidden="true"
                      className="size-6 shrink-0 rounded-sm border border-dashed border-slate-200"
                    />
                  )
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
      <p className="text-xs text-slate-500">Oldest run on the left, newest on the right (scroll sideways for older runs). Each square opens the run on GitHub.</p>
      <table className="sr-only">
        <caption>Run history, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Run</th>
            <th scope="col">Commit</th>
            <th scope="col">Variant</th>
            <th scope="col">Outcome</th>
            <th scope="col">Duration</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item, index) => (
            <tr key={`${item.run_id}-${item.variant}-${index}`}>
              <td>{runLabel(item)}</td>
              <td>{item.short_sha}</td>
              <td>{item.variant}</td>
              <td>{OUTCOMES[item.status].label}</td>
              <td>{formatTestDuration(item.duration_ms)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
