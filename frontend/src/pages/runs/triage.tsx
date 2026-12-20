import type { RunItem, RunVerdict, TriageLabel } from '../../api/client'

/** Most urgent first; the same order the API uses. */
export const TRIAGE_ORDER: TriageLabel[] = ['regression', 'new', 'known_flaky', 'seen_before']

// Each label has text and a symbol, so colour is never the only signal.
const TRIAGE: Record<TriageLabel, { label: string; symbol: string; className: string; hint: string }> = {
  regression: {
    label: 'Regression',
    symbol: '↺',
    className: 'border-red-200 bg-red-50 text-red-800',
    hint: 'This run reopened a failure group that was marked resolved.',
  },
  new: {
    label: 'New',
    symbol: '+',
    className: 'border-violet-200 bg-violet-50 text-violet-800',
    hint: "This run is the failure group's first occurrence.",
  },
  known_flaky: {
    label: 'Known flaky',
    symbol: '~',
    className: 'border-amber-200 bg-amber-50 text-amber-900',
    hint: 'The test is currently marked flaky on the default branch.',
  },
  seen_before: {
    label: 'Seen before',
    symbol: '•',
    className: 'border-slate-200 bg-slate-50 text-slate-700',
    hint: 'This failure happened in earlier runs too.',
  },
}

export function TriageBadge({ label }: { label: TriageLabel }) {
  const style = TRIAGE[label]
  return (
    <span
      title={style.hint}
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${style.className}`}
    >
      <span aria-hidden="true">{style.symbol}</span>
      {style.label}
    </span>
  )
}

/** "1 new", "2 regressions", "1 known flaky", "3 seen before". */
export function triageChipText(label: TriageLabel, count: number): string {
  if (label === 'regression') return `${count} ${count === 1 ? 'regression' : 'regressions'}`
  return `${count} ${TRIAGE[label].label.toLowerCase()}`
}

/** Non-zero triage counts of a run, most urgent first. */
export function TriageChips({ triage }: { triage: RunItem['triage'] }) {
  const labels = TRIAGE_ORDER.filter((label) => (triage[label] ?? 0) > 0)
  if (labels.length === 0) return null
  return (
    <ul aria-label="Triage" className="flex flex-wrap gap-1.5">
      {labels.map((label) => (
        <li
          key={label}
          title={TRIAGE[label].hint}
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${TRIAGE[label].className}`}
        >
          <span aria-hidden="true">{TRIAGE[label].symbol}</span>
          {triageChipText(label, triage[label] ?? 0)}
        </li>
      ))}
    </ul>
  )
}

/** "17 passed · 1 failed · 2 skipped" (skipped only when there are any). */
export function testCountsText(tests: RunItem['tests']): string {
  if (!tests) return 'No test results'
  const parts = [`${tests.passed} passed`, `${tests.failed} failed`]
  if (tests.skipped > 0) parts.push(`${tests.skipped} skipped`)
  return parts.join(' · ')
}

const VERDICTS: Record<RunVerdict['kind'], { title: string; icon: string; className: string }> = {
  passed: { title: 'Passed', icon: '✓', className: 'border-green-300 bg-green-50 text-green-900' },
  all_known_flaky: {
    title: 'Only known flaky failures',
    icon: '~',
    className: 'border-amber-300 bg-amber-50 text-amber-950',
  },
  needs_attention: { title: 'Needs attention', icon: '!', className: 'border-red-300 bg-red-50 text-red-900' },
  no_test_data: { title: 'No test data', icon: '?', className: 'border-slate-300 bg-slate-100 text-slate-800' },
}

/** The run's verdict as a banner: a heading, an icon and the sentence, never colour alone. */
export function VerdictBanner({ verdict }: { verdict: RunVerdict }) {
  const style = VERDICTS[verdict.kind]
  return (
    <section
      aria-labelledby="verdict-title"
      data-kind={verdict.kind}
      className={`flex items-start gap-3 rounded-lg border p-4 ${style.className}`}
    >
      <span
        aria-hidden="true"
        data-testid="verdict-icon"
        className="flex size-7 shrink-0 items-center justify-center rounded-full border border-current text-sm font-bold"
      >
        {style.icon}
      </span>
      <div className="min-w-0 space-y-0.5">
        <h2 id="verdict-title" className="text-sm font-semibold">
          {style.title}
        </h2>
        <p className="text-sm">{verdict.text}</p>
      </div>
    </section>
  )
}
