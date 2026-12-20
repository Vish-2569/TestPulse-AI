import { useSearchParams } from 'react-router'
import type { RepoSummary, SummaryWindow } from '../../api/client'
import { useRepoSummary } from '../../api/hooks'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { formatDuration, formatPercent, formatTimeAgo } from '../../format'
import { useRepo } from '../RepoRoute'
import { KpiTile } from './KpiTile'
import { LatestRuns, TopFailureGroups, TopFlakyTests } from './OverviewLists'
import { TrendChart } from './TrendChart'

export const WINDOWS: readonly SummaryWindow[] = [7, 14, 30]
export const DEFAULT_WINDOW: SummaryWindow = 14

export function parseWindow(value: string | null): SummaryWindow {
  return WINDOWS.find((days) => String(days) === value) ?? DEFAULT_WINDOW
}

function WindowSelector({ days, onChange }: { days: SummaryWindow; onChange: (days: SummaryWindow) => void }) {
  return (
    <fieldset className="flex items-center gap-2">
      <legend className="sr-only">Time window</legend>
      <span aria-hidden="true" className="text-sm text-slate-600">
        Window
      </span>
      <div className="inline-flex overflow-hidden rounded-md border border-slate-300 bg-white">
        {WINDOWS.map((option) => (
          <label
            key={option}
            className="cursor-pointer border-l border-slate-300 px-3 py-1.5 text-sm first:border-l-0 has-checked:bg-indigo-600 has-checked:text-white has-focus-visible:outline-2 has-focus-visible:outline-indigo-600"
          >
            <input
              type="radio"
              name="window"
              value={option}
              checked={days === option}
              onChange={() => onChange(option)}
              className="sr-only"
            />
            {option} days
          </label>
        ))}
      </div>
    </fieldset>
  )
}

function Tiles({ summary }: { summary: RepoSummary }) {
  const decided = summary.runs_succeeded + summary.runs_failed
  const branch = summary.default_branch
  const window = `the last ${summary.days} days`
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <KpiTile
        title="Run success rate"
        value={summary.run_success_rate == null ? null : formatPercent(summary.run_success_rate)}
        detail={`${summary.runs_succeeded} of ${decided} runs`}
        explanation={`Successful ÷ (successful + failed) completed workflow runs on ${branch} in ${window}. Cancelled and skipped runs are not counted.`}
      />
      <KpiTile
        title="Open failure groups"
        value={String(summary.open_failure_groups)}
        detail={`${summary.new_failure_groups} new`}
        explanation={`Failure groups on any branch that are not resolved. “New” counts the open groups first seen in ${window}.`}
      />
      <KpiTile
        title="Flaky tests"
        value={String(summary.flaky_tests)}
        detail={`${summary.failing_tests} failing`}
        explanation={`Tests whose latest flakiness score (from recent ${branch} runs) is “flaky”. “Failing” counts tests that fail consistently instead.`}
      />
      <KpiTile
        title="Median CI duration"
        value={summary.median_run_duration_seconds == null ? null : formatDuration(summary.median_run_duration_seconds)}
        detail={`completed runs on ${branch}`}
        explanation={`The median duration, from start to finish, of completed workflow runs on ${branch} in ${window}.`}
      />
    </div>
  )
}

export function OverviewPage() {
  const repo = useRepo()
  const [params, setParams] = useSearchParams()
  const days = parseWindow(params.get('days'))
  const summary = useRepoSummary(repo.id, days)

  const changeWindow = (next: SummaryWindow) => {
    setParams(
      (current) => {
        const updated = new URLSearchParams(current)
        updated.set('days', String(next))
        return updated
      },
      { replace: true },
    )
  }

  const data = summary.data
  const hasRuns = data ? data.trend.some((day) => day.passed + day.failed > 0) : false
  return (
    <section aria-labelledby="page-title" className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
            Overview
          </h1>
          <p className="text-sm text-slate-600">
            {repo.owner}/{repo.name}
          </p>
          {data && (
            <p className="text-xs text-slate-500">
              {data.last_synced_at ? `Last synced ${formatTimeAgo(data.last_synced_at)}` : 'Not synced yet'}
            </p>
          )}
        </div>
        <div className="flex items-center gap-3">
          {summary.isFetching && data && (
            <span role="status" className="text-xs text-slate-500">
              Updating…
            </span>
          )}
          <WindowSelector days={days} onChange={changeWindow} />
        </div>
      </div>

      {summary.isPending ? (
        <LoadingState label="Loading overview…" rows={6} />
      ) : summary.isError ? (
        <ErrorState title="Could not load the overview" error={summary.error} onRetry={() => void summary.refetch()} />
      ) : (
        <>
          <Tiles summary={summary.data} />
          <section aria-labelledby="trend-title" className="rounded-lg border border-slate-200 bg-white p-4">
            <h2 id="trend-title" className="mb-3 text-sm font-semibold text-slate-900">
              Runs per day on {summary.data.default_branch}
            </h2>
            {hasRuns ? (
              <TrendChart trend={summary.data.trend} branch={summary.data.default_branch} />
            ) : (
              <EmptyState
                title="No completed runs"
                hint={`No run on ${summary.data.default_branch} finished in the last ${days} days.`}
              />
            )}
          </section>
          {/* Latest runs spans the full width from 1024px so each run fits on one line. */}
          <div className="grid gap-4 lg:grid-cols-2">
            <TopFailureGroups repoId={repo.id} groups={summary.data.top_failure_groups} days={days} />
            <TopFlakyTests repoId={repo.id} tests={summary.data.top_flaky_tests} />
            <div className="lg:col-span-2">
              <LatestRuns repoId={repo.id} runs={summary.data.latest_runs} />
            </div>
          </div>
        </>
      )}
    </section>
  )
}
