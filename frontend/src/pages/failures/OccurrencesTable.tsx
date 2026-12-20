import type { Occurrence } from '../../api/client'
import { useOccurrences, OCCURRENCES_PAGE_SIZE } from '../../api/hooks'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { Pagination } from '../../components/Pagination'
import { formatTimeAgo } from '../../format'

type OccurrencesTableProps = { groupId: number; page: number; onPage: (page: number) => void }

/** GitHub's "#22"; runs stored before run_number was recorded fall back to the run id. */
export function runLabel(occurrence: Pick<Occurrence, 'run_number' | 'github_run_id'>): string {
  return occurrence.run_number != null ? `#${occurrence.run_number}` : `Run ${occurrence.github_run_id}`
}

export function OccurrencesTable({ groupId, page, onPage }: OccurrencesTableProps) {
  const occurrences = useOccurrences(groupId, page)
  return (
    <section aria-labelledby="occurrences-title" className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <h2 id="occurrences-title" className="text-base font-semibold text-slate-900">
        Occurrences
      </h2>
      {occurrences.isPending ? (
        <LoadingState label="Loading occurrences…" />
      ) : occurrences.isError ? (
        <ErrorState title="Could not load occurrences" error={occurrences.error} onRetry={() => void occurrences.refetch()} />
      ) : occurrences.data.items.length === 0 ? (
        <EmptyState title="No occurrences" hint="The runs of this group were deleted." />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[36rem] text-left text-sm">
              <caption className="sr-only">Runs where this failure occurred, newest first</caption>
              <thead className="border-b border-slate-200 text-xs text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-3 font-medium">Run</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Branch</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Commit</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Variant</th>
                  <th scope="col" className="py-2 font-medium">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {occurrences.data.items.map((occurrence) => (
                  <tr key={occurrence.failure_id}>
                    <td className="py-2 pr-3 whitespace-nowrap">
                      <a
                        href={occurrence.html_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        title={occurrence.workflow_name}
                        className="text-indigo-700 underline hover:text-indigo-900"
                      >
                        {runLabel(occurrence)}
                        {occurrence.run_attempt > 1 ? ` (attempt ${occurrence.run_attempt})` : ''}
                        <span className="sr-only"> ({occurrence.workflow_name}, opens GitHub in a new tab)</span>
                      </a>
                      {occurrence.is_first && (
                        <span className="ml-2 rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-800">
                          first
                        </span>
                      )}
                    </td>
                    <td className="max-w-48 truncate py-2 pr-3" title={occurrence.head_branch ?? undefined}>
                      {occurrence.head_branch ?? '—'}
                    </td>
                    <td className="py-2 pr-3 font-mono text-xs" title={occurrence.head_sha}>
                      {occurrence.short_sha}
                    </td>
                    <td className="py-2 pr-3">{occurrence.variant ?? '—'}</td>
                    <td className="py-2 whitespace-nowrap" title={occurrence.run_created_at}>
                      {formatTimeAgo(occurrence.run_created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            label="Occurrence pages"
            page={page}
            pageSize={OCCURRENCES_PAGE_SIZE}
            total={occurrences.data.total}
            onPage={onPage}
          />
        </>
      )}
    </section>
  )
}
