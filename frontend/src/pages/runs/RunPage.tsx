import { Link, useParams } from 'react-router'
import { ApiError, type RunDetail, type RunFailure } from '../../api/client'
import { useRun } from '../../api/hooks'
import { CategoryBadge } from '../../components/CategoryBadge'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { LoadingState } from '../../components/LoadingState'
import { StatusBadge } from '../../components/StatusBadge'
import { formatDuration, formatTestDuration, formatTimeAgo } from '../../format'
import { groupPath, repoPath, testPath } from '../../navigation'
import { Breakable, runStatus } from '../overview/OverviewLists'
import { useRepo } from '../RepoRoute'
import { runLabel } from './RunsPage'
import { TriageBadge, VerdictBanner } from './triage'

const card = 'space-y-3 rounded-lg border border-slate-200 bg-white p-4'
const externalLink = 'text-indigo-700 underline hover:text-indigo-900'

function Header({ run }: { run: RunDetail }) {
  const started = run.started_at ?? run.created_at
  return (
    <section aria-label="Run summary" className={card}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <h1 id="page-title" className="text-2xl font-semibold tracking-tight text-slate-900">
              {runLabel(run)}
            </h1>
            <StatusBadge {...runStatus(run)} />
          </div>
          <p className="text-sm text-slate-700">{run.workflow_name}</p>
        </div>
        <a
          href={run.html_url}
          target="_blank"
          rel="noopener noreferrer"
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          View on GitHub<span className="sr-only"> (opens in a new tab)</span>
        </a>
      </div>
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-5">
        <div className="min-w-0">
          <dt className="text-xs text-slate-600">Branch</dt>
          <dd className="truncate" title={run.branch ?? undefined}>
            {run.branch ?? '(no branch)'}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Commit</dt>
          <dd className="font-mono" title={run.head_sha}>
            {run.short_sha}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Event</dt>
          <dd>{run.event}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Started</dt>
          <dd title={started}>{formatTimeAgo(started)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Duration</dt>
          <dd className="tabular-nums">{formatDuration(run.duration_seconds)}</dd>
        </div>
      </dl>
    </section>
  )
}

function Jobs({ run }: { run: RunDetail }) {
  return (
    <section aria-labelledby="jobs-title" className={card}>
      <h2 id="jobs-title" className="text-base font-semibold text-slate-900">
        Jobs
      </h2>
      {run.jobs.length === 0 ? (
        <p className="text-sm text-slate-600">No jobs recorded for this run.</p>
      ) : (
        <ul aria-label="Jobs" className="divide-y divide-slate-100 text-sm">
          {run.jobs.map((job) => (
            <li key={job.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
              <StatusBadge {...runStatus(job)} />
              <a href={job.html_url} target="_blank" rel="noopener noreferrer" className={`min-w-0 break-words ${externalLink}`}>
                {job.name}
              </a>
              {job.failed_step && <span className="text-xs text-slate-600">Failed at “{job.failed_step}”</span>}
              <span className="ml-auto text-xs text-slate-600 tabular-nums">{formatDuration(job.duration_seconds)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Variants({ run }: { run: RunDetail }) {
  return (
    <section aria-labelledby="variants-title" className={card}>
      <h2 id="variants-title" className="text-base font-semibold text-slate-900">
        Tests by variant
      </h2>
      {run.variants.length === 0 ? (
        <p className="text-sm text-slate-600">No test results for this run.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Test results per variant</caption>
            <thead className="text-xs text-slate-600">
              <tr>
                <th scope="col" className="py-1 pr-4 font-medium">
                  Variant
                </th>
                <th scope="col" className="py-1 pr-4 text-right font-medium">
                  Passed
                </th>
                <th scope="col" className="py-1 pr-4 text-right font-medium">
                  Failed
                </th>
                <th scope="col" className="py-1 pr-4 text-right font-medium">
                  Skipped
                </th>
                <th scope="col" className="py-1 pr-4 text-right font-medium">
                  Total
                </th>
                <th scope="col" className="py-1 text-right font-medium">
                  Duration
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 tabular-nums">
              {run.variants.map((variant) => (
                <tr key={variant.variant}>
                  <th scope="row" className="py-1.5 pr-4 font-mono text-xs font-normal whitespace-nowrap">
                    {variant.variant}
                  </th>
                  <td className="py-1.5 pr-4 text-right">{variant.passed}</td>
                  <td className={`py-1.5 pr-4 text-right ${variant.failed > 0 ? 'font-semibold text-red-800' : ''}`}>
                    {variant.failed}
                  </td>
                  <td className="py-1.5 pr-4 text-right">{variant.skipped}</td>
                  <td className="py-1.5 pr-4 text-right">{variant.total}</td>
                  <td className="py-1.5 text-right whitespace-nowrap">{formatTestDuration(variant.duration_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function FailureItem({ failure, repoId }: { failure: RunFailure; repoId: number }) {
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <TriageBadge label={failure.triage} />
        <CategoryBadge category={failure.category} source={failure.category_source} />
        {failure.variant && <span className="font-mono text-xs text-slate-600">{failure.variant}</span>}
      </div>
      {failure.test_name && failure.test_id != null ? (
        <Link to={testPath(repoId, failure.test_id)} className="block font-mono text-sm text-slate-900 hover:text-indigo-700 hover:underline">
          <Breakable text={failure.test_name} />
        </Link>
      ) : (
        failure.test_name && <p className="font-mono text-sm break-all">{failure.test_name}</p>
      )}
      <p className="text-sm text-slate-700">
        Failure group:{' '}
        <Link to={groupPath(repoId, failure.group_id)} className="break-words text-indigo-700 underline hover:text-indigo-900">
          {failure.title}
        </Link>
      </p>
    </li>
  )
}

function Failures({ run, repoId }: { run: RunDetail; repoId: number }) {
  if (run.failures.length === 0) return null
  return (
    <section aria-labelledby="failures-title" className={card}>
      <h2 id="failures-title" className="text-base font-semibold text-slate-900">
        Failures ({run.failures.length})
      </h2>
      <ul aria-label="Failures" className="divide-y divide-slate-100">
        {run.failures.map((failure) => (
          <FailureItem key={failure.failure_id} failure={failure} repoId={repoId} />
        ))}
      </ul>
    </section>
  )
}

export function RunPage() {
  const repo = useRepo()
  const runId = Number(useParams().runId)
  const run = useRun(runId)
  const listPath = repoPath(repo.id, 'runs')

  if (run.isPending) return <LoadingState label="Loading run…" rows={6} />
  if (run.isError) {
    if (run.error instanceof ApiError && run.error.status === 404) {
      return (
        <EmptyState
          title="Run not found"
          hint={`There is no run with id ${runId}.`}
          action={
            <Link to={listPath} className="text-sm font-medium text-indigo-700 underline">
              Back to runs
            </Link>
          }
        />
      )
    }
    return <ErrorState title="Could not load the run" error={run.error} onRetry={() => void run.refetch()} />
  }

  const data = run.data
  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <Link to={listPath} className="text-sm text-indigo-700 underline">
        <span aria-hidden="true">← </span>All runs
      </Link>
      <Header run={data} />
      <VerdictBanner verdict={data.verdict} />
      <Failures run={data} repoId={repo.id} />
      <Variants run={data} />
      <Jobs run={data} />
    </section>
  )
}
