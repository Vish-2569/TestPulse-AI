import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import type { Category, FailureGroupQuery } from '../../api/client'
import { useFailureGroups } from '../../api/hooks'
import { CategoryBadge } from '../../components/CategoryBadge'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { Pagination } from '../../components/Pagination'
import { formatTimeAgo } from '../../format'
import { repoPath } from '../../navigation'
import { useRepo } from '../RepoRoute'
import { CATEGORIES, CATEGORY_LABELS } from './analysisText'

export const PAGE_SIZE = 20
export const SEARCH_DEBOUNCE_MS = 300
const STATUS_VALUES = ['open', 'resolved', 'all'] as const
const SORT_VALUES = ['last_seen', 'first_seen', 'occurrences'] as const
type Status = (typeof STATUS_VALUES)[number]
type Sort = (typeof SORT_VALUES)[number]

const STATUSES: { value: Status; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'all', label: 'All' },
]
const SORTS: { value: Sort; label: string }[] = [
  { value: 'last_seen', label: 'Last seen' },
  { value: 'first_seen', label: 'First seen' },
  { value: 'occurrences', label: 'Occurrences' },
]
const DEFAULTS = { status: 'open', sort: 'last_seen', page: '1' } as const

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return allowed.find((option) => option === value) ?? fallback
}

/** Every filter lives in the URL; defaults are left out to keep URLs short. */
function useListParams() {
  const [params, setParams] = useSearchParams()
  const query = {
    status: pick<Status>(params.get('status'), STATUS_VALUES, 'open'),
    category: pick<Category | ''>(params.get('category'), CATEGORIES, '') || undefined,
    q: params.get('q')?.trim() || undefined,
    sort: pick<Sort>(params.get('sort'), SORT_VALUES, 'last_seen'),
    page: Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1),
    page_size: PAGE_SIZE,
  } satisfies FailureGroupQuery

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

function SearchBox({ value, onSearch }: { value: string; onSearch: (value: string) => void }) {
  const [text, setText] = useState(value)
  const [synced, setSynced] = useState(value)
  // Follow outside changes to the URL (e.g. "Clear filters") without fighting the user's typing.
  if (value !== synced) {
    setSynced(value)
    setText(value)
  }
  // Only typing restarts the timer; a new onSearch function from a re-render must not.
  const onSearchRef = useRef(onSearch)
  useEffect(() => {
    onSearchRef.current = onSearch
  })
  useEffect(() => {
    if (text.trim() === value) return
    const timer = setTimeout(() => onSearchRef.current(text.trim()), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [text, value])
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <label htmlFor="failure-search" className="text-xs font-medium text-slate-600">
        Search
      </label>
      <input
        id="failure-search"
        type="search"
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="Title or test name"
        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
      />
    </div>
  )
}

function emptyState(status: Status, filtered: boolean, onClear: () => void) {
  if (filtered) {
    return (
      <EmptyState
        title="No failure groups match these filters"
        hint="Try another category or search, or clear the filters."
        action={
          <button
            type="button"
            onClick={onClear}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Clear filters
          </button>
        }
      />
    )
  }
  if (status === 'open') {
    return <EmptyState title="No open failure groups" hint="Every known failure is resolved. New failures appear here after the next sync." />
  }
  if (status === 'resolved') {
    return <EmptyState title="No resolved failure groups" hint="Groups you mark as resolved appear here." />
  }
  return <EmptyState title="No failure groups yet" hint="Failures are grouped after failed runs are synced." />
}

export function FailuresPage() {
  const repo = useRepo()
  const { query, update } = useListParams()
  const groups = useFailureGroups(repo.id, query)
  const filtered = Boolean(query.category || query.q)
  const clearFilters = () => update({ category: undefined, q: undefined })

  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <div>
        <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
          Failure groups
        </h1>
        <p className="text-sm text-slate-600">
          {repo.owner}/{repo.name}
        </p>
      </div>

      <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
        <div role="group" aria-label="Status" className="inline-flex overflow-hidden rounded-md border border-slate-300">
          {STATUSES.map((option) => (
            <button
              key={option.value}
              type="button"
              aria-pressed={query.status === option.value}
              onClick={() => update({ status: option.value })}
              className="border-l border-slate-300 px-3 py-1.5 text-sm first:border-l-0 aria-pressed:bg-indigo-600 aria-pressed:text-white"
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <SearchBox value={query.q ?? ''} onSearch={(q) => update({ q })} />
          <div className="flex flex-col gap-1">
            <label htmlFor="failure-category" className="text-xs font-medium text-slate-600">
              Category
            </label>
            <select
              id="failure-category"
              value={query.category ?? ''}
              onChange={(event) => update({ category: event.target.value })}
              className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
            >
              <option value="">All categories</option>
              {CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {CATEGORY_LABELS[category]}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="failure-sort" className="text-xs font-medium text-slate-600">
              Sort by
            </label>
            <select
              id="failure-sort"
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

      {groups.isPending ? (
        <LoadingState label="Loading failure groups…" rows={5} />
      ) : groups.isError ? (
        <ErrorState title="Could not load failure groups" error={groups.error} onRetry={() => void groups.refetch()} />
      ) : groups.data.items.length === 0 ? (
        emptyState(query.status, filtered, clearFilters)
      ) : (
        <div className="space-y-3">
          <ul aria-label="Failure groups" className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {groups.data.items.map((group) => (
              <li key={group.id} className="space-y-2 px-4 py-3">
                <div className="flex flex-wrap items-start gap-2">
                  <Link
                    to={`${repoPath(repo.id, 'failures')}/${group.id}`}
                    className="min-w-0 font-medium break-words text-slate-900 hover:text-indigo-700 hover:underline"
                  >
                    {group.title}
                  </Link>
                  {group.reopened_count > 0 && (
                    <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900">
                      <span aria-hidden="true">↺ </span>Regressed
                    </span>
                  )}
                  {group.status === 'resolved' && (
                    <span className="rounded-full border border-green-200 bg-green-50 px-2 py-0.5 text-xs font-medium text-green-800">
                      <span aria-hidden="true">✓ </span>Resolved
                    </span>
                  )}
                </div>
                {group.test_name && <p className="font-mono text-xs break-all text-slate-600">{group.test_name}</p>}
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                  <CategoryBadge category={group.category} source={group.category_source} agreement={group.agreement} />
                  <span>
                    {group.occurrence_count} {group.occurrence_count === 1 ? 'occurrence' : 'occurrences'}
                  </span>
                  <span title={group.first_seen_at ?? undefined}>First seen {formatTimeAgo(group.first_seen_at)}</span>
                  <span title={group.last_seen_at ?? undefined}>Last seen {formatTimeAgo(group.last_seen_at)}</span>
                </div>
              </li>
            ))}
          </ul>
          <Pagination
            label="Failure group pages"
            page={query.page}
            pageSize={PAGE_SIZE}
            total={groups.data.total}
            onPage={(page) => update({ page }, false)}
          />
        </div>
      )}
    </section>
  )
}
