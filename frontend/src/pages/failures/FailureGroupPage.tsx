import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { api, ApiError, type FailureGroupDetail, type GroupStatus } from '../../api/client'
import { useFailureGroup } from '../../api/hooks'
import { queryKeys } from '../../api/queryKeys'
import { CategoryBadge } from '../../components/CategoryBadge'
import { ConfirmDialog } from '../../components/ConfirmDialog'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { GroupStatusBadge } from '../../components/GroupStatusBadge'
import { LoadingState } from '../../components/LoadingState'
import { formatTimeAgo } from '../../format'
import { repoPath } from '../../navigation'
import { useRepo } from '../RepoRoute'
import { AdminNote } from '../../auth/AdminNote'
import { useAdmin } from '../../auth/admin'
import { AnalysisCard } from './AnalysisCard'
import { OccurrencesTable } from './OccurrencesTable'

function StatusActionButton({ group }: { group: FailureGroupDetail }) {
  const repo = useRepo()
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const resolving = group.status === 'open'
  const target: GroupStatus = resolving ? 'resolved' : 'open'
  const mutation = useMutation({
    mutationFn: (status: GroupStatus) => api.failureGroups.setStatus(group.id, status),
    onSuccess: (updated) => {
      // Show the new status at once; the refetch below fills in everything else.
      queryClient.setQueryData<FailureGroupDetail>(queryKeys.failureGroups.detail(group.id), (current) =>
        current ? { ...current, ...updated } : current,
      )
      setConfirming(false)
      // The detail, the lists of every status tab and the overview counts all change.
      void queryClient.invalidateQueries({ queryKey: queryKeys.failureGroups.all })
      void queryClient.invalidateQueries({ queryKey: queryKeys.repos.summaries(repo.id) })
    },
    onError: (error) => {
      // The session expired: the sign-in dialog opens instead (see AdminProvider).
      if (error instanceof ApiError && error.status === 401) setConfirming(false)
    },
  })
  const open = () => {
    mutation.reset()
    setConfirming(true)
  }
  const cancel = useCallback(() => setConfirming(false), [])
  const label = resolving ? 'Mark resolved' : 'Reopen'
  return (
    <>
      <button
        type="button"
        onClick={open}
        className="rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
      >
        {label}
      </button>
      <ConfirmDialog
        open={confirming}
        title={resolving ? 'Mark this group resolved?' : 'Reopen this group?'}
        message={
          resolving
            ? 'It moves to the Resolved list. If the failure happens again, it reopens as Regressed.'
            : 'It moves back to the Open list.'
        }
        confirmLabel={label}
        pendingLabel={resolving ? 'Resolving…' : 'Reopening…'}
        onConfirm={() => {
          if (!mutation.isPending) mutation.mutate(target)
        }}
        onCancel={cancel}
        busy={mutation.isPending}
        error={
          mutation.isError
            ? `Could not update the status: ${mutation.error instanceof Error ? mutation.error.message : 'unknown error'}`
            : null
        }
      />
    </>
  )
}

/** Resolve / Reopen for admins; everyone else sees why the button is missing. */
function StatusAction({ group }: { group: FailureGroupDetail }) {
  const admin = useAdmin()
  if (!admin.signedIn) {
    return <AdminNote />
  }
  return <StatusActionButton group={group} />
}

function Header({ group }: { group: FailureGroupDetail }) {
  const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`
  return (
    <section aria-label="Failure group summary" className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <h1 id="page-title" className="text-xl font-semibold tracking-tight break-words text-slate-900">
            {group.title}
          </h1>
          {group.test_name && <p className="font-mono text-xs break-all text-slate-600">{group.test_name}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <GroupStatusBadge status={group.status} reopenedCount={group.reopened_count} />
            <CategoryBadge category={group.category} source={group.category_source} agreement={group.agreement} />
          </div>
        </div>
        <StatusAction group={group} />
      </div>
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs text-slate-600">First seen</dt>
          <dd title={group.first_seen_at ?? undefined}>{formatTimeAgo(group.first_seen_at)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Last seen</dt>
          <dd title={group.last_seen_at ?? undefined}>{formatTimeAgo(group.last_seen_at)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Occurrences</dt>
          <dd>{group.occurrence_count}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Affected</dt>
          <dd>
            {plural(group.variant_count, 'variant', 'variants')} · {plural(group.branch_count, 'branch', 'branches')}
          </dd>
        </div>
      </dl>
    </section>
  )
}

export function FailureGroupPage() {
  const repo = useRepo()
  const groupId = Number(useParams().groupId)
  const group = useFailureGroup(groupId)
  const [params, setParams] = useSearchParams()
  const page = Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1)
  const listPath = repoPath(repo.id, 'failures')

  if (group.isPending) return <LoadingState label="Loading failure group…" rows={6} />
  if (group.isError) {
    if (group.error instanceof ApiError && group.error.status === 404) {
      return (
        <EmptyState
          title="Failure group not found"
          hint={`There is no failure group with id ${groupId}.`}
          action={
            <Link to={listPath} className="text-sm font-medium text-indigo-700 underline">
              Back to failure groups
            </Link>
          }
        />
      )
    }
    return <ErrorState title="Could not load the failure group" error={group.error} onRetry={() => void group.refetch()} />
  }

  const data = group.data
  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <Link to={listPath} className="text-sm text-indigo-700 underline">
        <span aria-hidden="true">← </span>All failure groups
      </Link>
      <Header group={data} />
      <AnalysisCard groupId={data.id} />
      <details className="rounded-lg border border-slate-200 bg-white p-4">
        <summary className="cursor-pointer text-base font-semibold text-slate-900">Signature</summary>
        <pre className="mt-3 overflow-x-auto rounded-md bg-slate-50 p-3 font-mono text-xs whitespace-pre-wrap break-all text-slate-800">
          {data.signature}
        </pre>
        <p className="mt-2 text-xs text-slate-500">Fingerprint {data.fingerprint}</p>
      </details>
      {data.related_groups.length > 0 && (
        <section aria-labelledby="related-title" className="rounded-lg border border-slate-200 bg-white p-4">
          <h2 id="related-title" className="text-base font-semibold text-slate-900">
            Related groups
          </h2>
          <p className="text-xs text-slate-600">Groups in the same cluster: likely the same root cause.</p>
          <ul className="mt-2 space-y-1 text-sm">
            {data.related_groups.map((related) => (
              <li key={related.id}>
                <Link to={`${listPath}/${related.id}`} className="text-indigo-700 underline hover:text-indigo-900">
                  {related.title}
                </Link>{' '}
                <span className="text-xs text-slate-500">({related.occurrence_count})</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <OccurrencesTable
        groupId={data.id}
        page={page}
        onPage={(next) =>
          setParams((current) => {
            const updated = new URLSearchParams(current)
            if (next === 1) updated.delete('page')
            else updated.set('page', String(next))
            return updated
          })
        }
      />
    </section>
  )
}
