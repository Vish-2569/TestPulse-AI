import { Link, useSearchParams } from 'react-router'
import type { RunConclusionFilter, RunQuery } from '../../api/client'
import { useBranches, useRuns } from '../../api/hooks'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { Pagination } from '../../components/Pagination'
import { StatusBadge } from '../../components/StatusBadge'
import { formatDuration, formatTimeAgo } from '../../format'
import { runPath } from '../../navigation'
import { runStatus } from '../overview/OverviewLists'
import { useRepo } from '../RepoRoute'
import { testCountsText, TriageChips } from './triage'

export const RUNS_PAGE_SIZE = 20
const CONCLUSIONS: { value: RunConclusionFilter; label: string }[] = [
  { value: 'all', label: 'All conclusions' },
  { value: 'success', label: 'Success' },
  { value: 'failure', label: 'Failure' },
  { value: 'cancelled', label: 'Cancelled' },
]
// GitHub Actions events most workflows use; any other value in the URL is still offered.
const EVENTS = ['push', 'pull_request', 'schedule', 'workflow_dispatch', 'merge_group']
const DEFAULTS = { conclusion: 'all', page: '1' } as const

/** "#22", or the GitHub run id when the run number is not synced yet. */
export function runLabel(run: { run_number: number | null; github_run_id: number }): string {
  return run.run_number == null ? `Run ${run.github_run_id}` : `#${run.run_number}`
}

/** Every filter lives in the URL; defaults are left out to keep URLs short. */
function useListParams() {
  const [params, setParams] = useSearchParams()
  const conclusion = CONCLUSIONS.find((option) => option.value === params.get('conclusion'))?.value ?? 'all'
  const query = {
    branch: params.get('branch') || undefined,
    conclusion,
    event: params.get('event') || undefined,
    page: Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1),
    page_size: RUNS_PAGE_SIZE,
  } satisfies RunQuery

  const update = (changes: Record<string, string | number | undefined>, resetPage = true) => {
    setParams((current) => {
      const next = new URLSearchParams(current)
      for (const [key, value] of Object.entries({ ...changes, ...(resetPage ? { page: undefined } : {}) })) {
        const text = value === undefined ? '' : String(value)
        if (!text || DEFAULTS[key as keyof typeof DEFAULTS] === text) next.delete(key)
        else next.set(key, text)
      }
      return next
    })
  }
  return { query, update }
}

const select = 'rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm'

export function RunsPage() {
  const repo = useRepo()
  const { query, update } = useListParams()
  const runs = useRuns(repo.id, query)
  const branches = useBranches(repo.id)
  const filtered = Boolean(query.branch || query.event || query.conclusion !== 'all')
  const events = query.event && !EVENTS.includes(query.event) ? [...EVENTS, query.event] : EVENTS
  const branchNames = branches.data?.map((branch) => branch.name) ?? []

  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <div>
        <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
          Runs
        </h1>
        <p className="text-sm text-slate-600">
          {repo.owner}/{repo.name}
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor="run-branch" className="text-xs font-medium text-slate-600">
            Branch
          </label>
          <select
            id="run-branch"
            value={query.branch ?? ''}
            onChange={(event) => update({ branch: event.target.value })}
            className={`${select} max-w-64`}
          >
            <option value="">All branches</option>
            {branches.data?.map((branch) => (
              <option key={branch.name} value={branch.name}>
                {branch.name} ({branch.runs})
              </option>
            ))}
            {query.branch && !branchNames.includes(query.branch) && <option value={query.branch}>{query.branch}</option>}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="run-conclusion" className="text-xs font-medium text-slate-600">
            Conclusion
          </label>
          <select
            id="run-conclusion"
            value={query.conclusion}
            onChange={(event) => update({ conclusion: event.target.value })}
            className={select}
          >
            {CONCLUSIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="run-event" className="text-xs font-medium text-slate-600">
            Event
          </label>
          <select
            id="run-event"
            value={query.event ?? ''}
            onChange={(event) => update({ event: event.target.value })}
            className={select}
          >
            <option value="">All events</option>
            {events.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {runs.isPending ? (
        <LoadingState label="Loading runs…" rows={5} />
      ) : runs.isError ? (
        <ErrorState title="Could not load runs" error={runs.error} onRetry={() => void runs.refetch()} />
      ) : runs.data.items.length === 0 ? (
        filtered ? (
          <EmptyState
            title="No runs match these filters"
            hint="Try another branch, conclusion or event, or clear the filters."
            action={
              <button
                type="button"
                onClick={() => update({ branch: undefined, conclusion: undefined, event: undefined })}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Clear filters
              </button>
            }
          />
        ) : (
          <EmptyState title="No runs yet" hint="Runs appear here after the first sync." />
        )
      ) : (
        <div className="space-y-3">
          <ul aria-label="Runs" className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {runs.data.items.map((run) => {
              const branch = run.branch ?? '(no branch)'
              return (
                <li key={run.id} className="space-y-2 px-4 py-3 text-sm">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <StatusBadge {...runStatus(run)} />
                    <Link
                      to={runPath(repo.id, run.id)}
                      className="font-semibold text-slate-900 hover:text-indigo-700 hover:underline"
                    >
                      {runLabel(run)} {run.workflow_name}
                    </Link>
                    <span title={branch} className="max-w-48 truncate font-medium text-slate-700 sm:max-w-64">
                      {branch}
                    </span>
                    <span className="font-mono text-xs text-slate-600" title={run.head_sha}>
                      {run.short_sha}
                    </span>
                    <span className="text-xs text-slate-600">{run.event}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                    <span title={run.started_at ?? run.created_at}>
                      Started {formatTimeAgo(run.started_at ?? run.created_at)}
                    </span>
                    <span className="tabular-nums">{formatDuration(run.duration_seconds)}</span>
                    <span>{testCountsText(run.tests)}</span>
                    <TriageChips triage={run.triage} />
                  </div>
                </li>
              )
            })}
          </ul>
          <Pagination
            label="Run pages"
            page={query.page}
            pageSize={RUNS_PAGE_SIZE}
            total={runs.data.total}
            onPage={(page) => update({ page }, false)}
          />
        </div>
      )}
    </section>
  )
}
