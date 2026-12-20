import { Fragment } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError, type TestDetail } from '../../api/client'
import { useTestDetail, useTestHistory } from '../../api/hooks'
import { EmptyState } from '../../components/EmptyState'
import { ErrorState } from '../../components/ErrorState'
import { FlakyStateBadge } from '../../components/FlakyStateBadge'
import { InfoToggle } from '../../components/InfoToggle'
import { LoadingState } from '../../components/LoadingState'
import { formatPercent, formatTestDuration, formatTimeAgo } from '../../format'
import { repoPath } from '../../navigation'
import { Breakable } from '../overview/OverviewLists'
import { useRepo } from '../RepoRoute'
import {
  compactVariantNames,
  explainVerdict,
  FLAKINESS_EXPLANATION,
  passRateCounts,
  resultsExplanation,
  sameCommitSummary,
  STATE_LABELS,
  windowNote,
} from './evidenceText'
import { HistoryGrid } from './HistoryGrid'

const card = 'space-y-3 rounded-lg border border-slate-200 bg-white p-4'
const externalLink = 'text-indigo-700 underline hover:text-indigo-900'

function Header({ test }: { test: TestDetail }) {
  const { evidence } = test
  const executed = test.passed + test.failed + test.error
  return (
    <section aria-label="Test summary" className={card}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <h1 id="page-title" className="font-mono text-lg font-semibold text-slate-900">
            <Breakable text={test.full_name} />
          </h1>
          {test.file && <p className="font-mono text-xs break-all text-slate-600">{test.file}</p>}
          <FlakyStateBadge state={evidence.state} />
        </div>
        {test.failure_group_id != null && (
          <Link
            to={`${repoPath(test.repo.id, 'failures')}/${test.failure_group_id}`}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            See failure group
          </Link>
        )}
      </div>
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div>
          <dt className="flex items-center gap-1 text-xs text-slate-600">
            Flakiness
            <InfoToggle label="How is “Flakiness” calculated?" align="left">
              {FLAKINESS_EXPLANATION}
            </InfoToggle>
          </dt>
          <dd>{formatPercent(evidence.score)}</dd>
        </div>
        <div>
          <dt className="flex items-center gap-1 text-xs text-slate-600">
            Pass rate on {evidence.branch}
            <InfoToggle label="How is the pass rate counted?" align="left">
              {resultsExplanation(test)}
            </InfoToggle>
          </dt>
          <dd>
            {formatPercent(test.pass_rate)}
            {executed > 0 && <span className="block text-xs text-slate-500">{passRateCounts(test)}</span>}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Median duration</dt>
          <dd>{formatTestDuration(test.median_duration_ms)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">p90 duration</dt>
          <dd>{formatTestDuration(test.p90_duration_ms)}</dd>
        </div>
      </dl>
    </section>
  )
}

function Verdict({ test }: { test: TestDetail }) {
  const { evidence, flaky } = test
  const stale = flaky != null && flaky.state !== evidence.state
  return (
    <section aria-labelledby="verdict-title" className={card}>
      <h2 id="verdict-title" className="text-base font-semibold text-slate-900">
        Why it's marked “{STATE_LABELS[evidence.state]}”
      </h2>
      <ul className="list-disc space-y-1 pl-5 text-sm text-slate-800">
        {explainVerdict(evidence).map((sentence) => (
          <li key={sentence}>{sentence}</li>
        ))}
      </ul>
      <p className="text-xs text-slate-500">{windowNote(evidence)}</p>
      {stale && (
        <p className="text-xs text-amber-900">
          The list still shows “{STATE_LABELS[flaky.state]}” from the last scoring ({formatTimeAgo(flaky.computed_at)});
          it updates after the next sync.
        </p>
      )}
    </section>
  )
}

type EvidenceRun = TestDetail['evidence']['same_commit'][number]['runs'][number]

const OUTCOME_SYMBOLS: Record<EvidenceRun['results'][number]['status'], string> = {
  passed: '✓',
  failed: '✗',
  error: '✗',
  skipped: '–',
}

/** "#2 (3.11 ✗, 3.12 ✓)"; screen readers hear "#2 (3.11 failed, 3.12 passed)". */
function EvidenceRunLink({ run, names }: { run: EvidenceRun; names: Record<string, string> }) {
  const label = run.run_number == null ? `Run ${run.github_run_id}` : `#${run.run_number}`
  return (
    <a
      href={run.html_url}
      target="_blank"
      rel="noopener noreferrer"
      title={run.results.map((result) => `${result.variant} ${result.status}`).join(', ')}
      className={externalLink}
    >
      {label} (
      {run.results.map((result, index) => (
        <Fragment key={result.variant}>
          {index > 0 && ', '}
          {names[result.variant] ?? result.variant} <span aria-hidden="true">{OUTCOME_SYMBOLS[result.status]}</span>
          <span className="sr-only">{result.status}</span>
        </Fragment>
      ))}
      )
    </a>
  )
}

function SameCommitEvidence({ test }: { test: TestDetail }) {
  const commits = test.evidence.same_commit
  if (commits.length === 0) return null
  const variants = new Set(test.by_variant.map((stats) => stats.variant))
  for (const commit of commits) {
    for (const run of commit.runs) for (const result of run.results) variants.add(result.variant)
  }
  const names = compactVariantNames([...variants].sort())
  return (
    <section aria-labelledby="same-commit-title" className={card}>
      <h2 id="same-commit-title" className="text-base font-semibold text-slate-900">
        Passed and failed on the same commit
      </h2>
      <ul className="divide-y divide-slate-100 text-sm">
        {commits.map((commit) => (
          <li key={commit.sha} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
            <span className="font-mono" title={commit.sha}>
              {commit.short_sha}
            </span>
            <span className="text-slate-700">{sameCommitSummary(commit)}</span>
            <span className="flex flex-wrap gap-x-3 gap-y-1">
              {commit.runs.map((run) => (
                <EvidenceRunLink key={run.run_id} run={run} names={names} />
              ))}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

function RunHistory({ testId, branch }: { testId: number; branch: string }) {
  const history = useTestHistory(testId)
  return (
    <section aria-labelledby="history-title" className={card}>
      <h2 id="history-title" className="text-base font-semibold text-slate-900">
        Run history on {branch}
      </h2>
      {history.isPending ? (
        <LoadingState label="Loading run history…" rows={2} />
      ) : history.isError ? (
        <ErrorState title="Could not load the run history" error={history.error} onRetry={() => void history.refetch()} />
      ) : history.data.length === 0 ? (
        <p className="text-sm text-slate-600">No results on {branch} yet.</p>
      ) : (
        <HistoryGrid items={history.data} />
      )}
    </section>
  )
}

export function TestPage() {
  const repo = useRepo()
  const testId = Number(useParams().testId)
  const detail = useTestDetail(testId, repo.default_branch)
  const listPath = repoPath(repo.id, 'flaky')

  if (detail.isPending) return <LoadingState label="Loading test…" rows={6} />
  if (detail.isError) {
    if (detail.error instanceof ApiError && detail.error.status === 404) {
      return (
        <EmptyState
          title="Test not found"
          hint={`There is no test with id ${testId}.`}
          action={
            <Link to={listPath} className="text-sm font-medium text-indigo-700 underline">
              Back to flaky tests
            </Link>
          }
        />
      )
    }
    return <ErrorState title="Could not load the test" error={detail.error} onRetry={() => void detail.refetch()} />
  }

  const test = detail.data
  return (
    <section aria-labelledby="page-title" className="space-y-5">
      <Link to={listPath} className="text-sm text-indigo-700 underline">
        <span aria-hidden="true">← </span>All flaky tests
      </Link>
      <Header test={test} />
      <Verdict test={test} />
      <RunHistory testId={test.test_case_id} branch={test.evidence.branch} />
      <SameCommitEvidence test={test} />
    </section>
  )
}
