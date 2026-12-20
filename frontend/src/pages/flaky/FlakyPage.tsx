import { Link, useSearchParams } from 'react-router'
import type { FlakyTestQuery } from '../../api/client'
import { useFlakyTests } from '../../api/hooks'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { FlakyStateBadge } from '../../components/FlakyStateBadge'
import { InfoToggle } from '../../components/InfoToggle'
import { LoadingState } from '../../components/LoadingState'
import { Pagination } from '../../components/Pagination'
import { SearchBox } from '../../components/SearchBox'
import { formatPercent, formatTimeAgo } from '../../format'
import { testPath } from '../../navigation'
import { Breakable } from '../overview/OverviewLists'
import { useRepo } from '../RepoRoute'
import { DETECTION_NOTE, FLAKINESS_EXPLANATION, plural, runsWithFailure } from './evidenceText'

export const FLAKY_PAGE_SIZE = 20
const STATE_VALUES = ['flaky', 'failing', 'all', 'insufficient_data', 'stable'] as const
const SORT_VALUES = ['score', 'failure_rate', 'last_failure'] as const
type StateFilter = (typeof STATE_VALUES)[number]
type Sort = (typeof SORT_VALUES)[number]

// "stable" stays reachable through the URL but has no tab: stable tests are rarely worth a list.
const STATE_TABS: { value: StateFilter; label: string }[] = [
  { value: 'flaky', label: 'Flaky' },
  { value: 'failing', label: 'Failing' },
  { value: 'all', label: 'All' },
  { value: 'insufficient_data', label: 'Not enough data' },
]
const SORTS: { value: Sort; label: string }[] = [
  { value: 'score', label: 'Flakiness' },
  { value: 'failure_rate', label: 'Failure rate' },
  { value: 'last_failure', label: 'Last failure' },
]
const DEFAULTS = { state: 'flaky', sort: 'score', page: '1' } as const

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return allowed.find((option) => option === value) ?? fallback
}

/** Every filter lives in the URL; defaults are left out to keep URLs short. */
function useListParams() {
  const [params, setParams] = useSearchParams()
  const query = {
    state: pick<StateFilter>(params.get('state'), STATE_VALUES, 'flaky'),
    q: params.get('q')?.trim() || undefined,
    sort: pick<Sort>(params.get('sort'), SORT_VALUES, 'score'),
    page: Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1),
    page_size: FLAKY_PAGE_SIZE,
  } satisfies FlakyTestQuery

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

function emptyState(state: StateFilter, searched: boolean, onClear: () => void) {
  if (searched) {
    return (
      <EmptyState
        title="No tests match this search"
        hint="Try another part of the test name, or clear the search."
        action={
          <button
            type="button"
            onClick={onClear}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Clear search
          </button>
        }
      />
    )
  }
  switch (state) {
    case 'flaky':
      return <EmptyState title="No flaky tests detected" hint={DETECTION_NOTE} />
    case 'failing':
      return <EmptyState title="No failing tests" hint="No test failed in every one of its latest runs." />
    case 'insufficient_data':
      return <EmptyState title="Every test has enough runs" hint="All scored tests have enough runs for a verdict." />
    case 'stable':
      return <EmptyState title="No stable tests" hint="Tests that keep the same result appear here." />
    case 'all':
      return <EmptyState title="No scored tests yet" hint="Tests are scored after runs with test results are synced." />
  }
}

export function FlakyPage() {
  const repo = useRepo()
  const { query, update } = useListParams()
  const tests = useFlakyTests(repo.id, query)
  const clearSearch = () => update({ q: undefined })

  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <div>
        <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
          Flaky tests
        </h1>
        <p className="text-sm text-slate-600">
          {repo.owner}/{repo.name}
        </p>
      </div>

      <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
        <div role="group" aria-label="State" className="inline-flex flex-wrap overflow-hidden rounded-md border border-slate-300">
          {STATE_TABS.map((option) => (
            <button
              key={option.value}
              type="button"
              aria-pressed={query.state === option.value}
              onClick={() => update({ state: option.value })}
              className="border-l border-slate-300 px-3 py-1.5 text-sm first:border-l-0 aria-pressed:bg-indigo-600 aria-pressed:text-white"
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <SearchBox id="flaky-search" placeholder="Test name" value={query.q ?? ''} onSearch={(q) => update({ q })} />
          <div className="flex flex-col gap-1">
            <label htmlFor="flaky-sort" className="text-xs font-medium text-slate-600">
              Sort by
            </label>
            <select
              id="flaky-sort"
              value={query.sort}
              onChange={(event) => update({ sort: event.target.value })}
              className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
            >
              {SORTS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {tests.isPending ? (
        <LoadingState label="Loading flaky tests…" rows={5} />
      ) : tests.isError ? (
        <ErrorState title="Could not load flaky tests" error={tests.error} onRetry={() => void tests.refetch()} />
      ) : tests.data.items.length === 0 ? (
        emptyState(query.state, Boolean(query.q), clearSearch)
      ) : (
        <div className="space-y-3">
          <ul aria-label="Tests" className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {tests.data.items.map((test) => (
              <li key={test.test_id} className="space-y-2 px-4 py-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <Link
                    to={testPath(repo.id, test.test_id)}
                    className="min-w-0 font-mono text-sm text-slate-900 hover:text-indigo-700 hover:underline"
                  >
                    <Breakable text={test.name} />
                  </Link>
                  <FlakyStateBadge state={test.state} />
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                  <span className="inline-flex items-center gap-1">
                    Flakiness {formatPercent(test.score)}
                    <InfoToggle label="How is “Flakiness” calculated?" align="left">
                      {FLAKINESS_EXPLANATION}
                    </InfoToggle>
                  </span>
                  <span>{runsWithFailure(test.failures, test.runs)}</span>
                  <span>{plural(test.flips, 'flip')}</span>
                  <span title={test.last_failure_at ?? undefined}>
                    {test.last_failure_at ? `Last failure ${formatTimeAgo(test.last_failure_at)}` : 'No failures'}
                  </span>
                </div>
              </li>
            ))}
          </ul>
          <Pagination
            label="Test pages"
            page={query.page}
            pageSize={FLAKY_PAGE_SIZE}
            total={tests.data.total}
            onPage={(page) => update({ page }, false)}
          />
        </div>
      )}
    </section>
  )
}
