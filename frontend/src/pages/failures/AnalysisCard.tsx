import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, ApiError, type Analysis } from '../../api/client'
import { useAnalysis } from '../../api/hooks'
import { queryKeys } from '../../api/queryKeys'
import { CategoryBadge } from '../../components/CategoryBadge'
import { useAdmin } from '../../auth/admin'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { agreementText, evidenceLabel, fallbackNote, sourceFooter, translateWarning, trustLabel } from './analysisText'

/** How long to wait before re-reading the analysis after a re-analysis was queued. */
export const timing = { reanalysisRefetchMs: 4000 }

// SECURITY: every AI and log string below is rendered as a React text node.
// Never use dangerouslySetInnerHTML or a markdown/HTML renderer for these fields.

function Evidence({ analysis }: { analysis: Analysis }) {
  if (analysis.evidence.length === 0) return null
  return (
    <section aria-label="Evidence" className="space-y-2">
      <h3 className="text-sm font-semibold text-slate-900">Evidence</h3>
      <p className="text-xs text-slate-600">{evidenceLabel(analysis.excerpt_source)}</p>
      <ol className="overflow-x-auto rounded-md bg-slate-900 p-3 font-mono text-xs leading-relaxed text-slate-100">
        {analysis.evidence.map((line) => (
          <li key={line.line} className="flex gap-3">
            <span className="shrink-0 text-slate-400 select-none">L{line.line}</span>
            <span className="break-all whitespace-pre-wrap">{line.text}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

function ReanalyseButton({ groupId }: { groupId: number }) {
  const queryClient = useQueryClient()
  const [message, setMessage] = useState<string | null>(null)
  const [queuedAt, setQueuedAt] = useState<number | null>(null)
  const mutation = useMutation({
    mutationFn: () => api.failureGroups.requestAnalysis(groupId),
    onSuccess: () => {
      setMessage('Re-analysis queued')
      setQueuedAt(Date.now())
    },
    onError: (error) => {
      setMessage(
        error instanceof ApiError && error.status === 409
          ? 'AI is disabled on the server'
          : `Could not queue a re-analysis: ${error instanceof Error ? error.message : 'unknown error'}`,
      )
    },
  })

  useEffect(() => {
    if (queuedAt === null) return
    const timer = setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.failureGroups.analysis(groupId) })
      void queryClient.invalidateQueries({ queryKey: queryKeys.failureGroups.detail(groupId) })
    }, timing.reanalysisRefetchMs)
    return () => clearTimeout(timer)
  }, [queuedAt, groupId, queryClient])

  return (
    <div className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={() => mutation.mutate()}
        disabled={mutation.isPending}
        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
      >
        Re-analyse
      </button>
      <p role="status" className="text-sm text-slate-700">
        {message}
      </p>
    </div>
  )
}

/** Re-analysis costs AI calls: admins only (the server enforces it too). */
function Reanalyse({ groupId }: { groupId: number }) {
  const admin = useAdmin()
  return admin.signedIn ? <ReanalyseButton groupId={groupId} /> : null
}

export function AnalysisCard({ groupId }: { groupId: number }) {
  const analysis = useAnalysis(groupId)
  return (
    <section aria-labelledby="analysis-title" className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
      <h2 id="analysis-title" className="text-base font-semibold text-slate-900">
        Analysis
      </h2>
      {analysis.isPending ? (
        <LoadingState label="Loading analysis…" />
      ) : analysis.isError ? (
        <ErrorState title="Could not load the analysis" error={analysis.error} onRetry={() => void analysis.refetch()} />
      ) : analysis.data === null ? (
        <EmptyState title="No analysis yet" hint="The group is analysed shortly after it is created." />
      ) : (
        <AnalysisBody analysis={analysis.data} />
      )}
      <Reanalyse groupId={groupId} />
    </section>
  )
}

function AnalysisBody({ analysis }: { analysis: Analysis }) {
  const agreement = agreementText(analysis)
  const fallback = fallbackNote(analysis.fallback_reason)
  return (
    <div className="space-y-4">
      {fallback && (
        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">{fallback}</p>
      )}
      <CategoryBadge category={analysis.category} source={analysis.source} agreement={analysis.agreement ?? null} />
      {analysis.summary && <p className="text-sm text-slate-900">{analysis.summary}</p>}
      <dl className="grid gap-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="font-medium text-slate-600">Likely cause</dt>
          <dd className="mt-1 text-slate-900">{analysis.likely_cause ?? '—'}</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-600">Next step</dt>
          <dd className="mt-1 text-slate-900">{analysis.next_step ?? '—'}</dd>
        </div>
      </dl>
      <div className="space-y-1 text-sm">
        <p className={analysis.status === 'verified' ? 'text-green-800' : 'text-amber-900'}>
          <span aria-hidden="true">{analysis.status === 'verified' ? '✓ ' : '⚠ '}</span>
          {trustLabel(analysis.status)}
        </p>
        {analysis.status !== 'verified' && analysis.warnings.length > 0 && (
          <ul aria-label="Warnings" className="list-disc space-y-0.5 pl-5 text-amber-900">
            {analysis.warnings.map((warning) => (
              <li key={warning}>{translateWarning(warning)}</li>
            ))}
          </ul>
        )}
        {agreement && <p className="text-slate-700">{agreement}</p>}
      </div>
      <Evidence analysis={analysis} />
      <footer className="space-y-1 border-t border-slate-100 pt-3 text-xs text-slate-500">
        {analysis.source === 'ai' && <p className="font-medium text-slate-700">AI-generated — verify before acting</p>}
        <p>{sourceFooter(analysis)}</p>
      </footer>
    </div>
  )
}
