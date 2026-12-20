import { Fragment, type ReactNode } from 'react'
import { Link } from 'react-router'
import type { RepoSummary } from '../../api/client'
import { CategoryBadge } from '../../components/CategoryBadge'
import { EmptyState } from '../../components/EmptyState'
import { InfoToggle } from '../../components/InfoToggle'
import { StatusBadge, type Status } from '../../components/StatusBadge'
import { formatDuration, formatPercent, formatTimeAgo } from '../../format'
import { repoPath, runPath, testPath } from '../../navigation'
import { FLAKINESS_EXPLANATION, runsWithFailure } from '../flaky/evidenceText'

type Run = RepoSummary['latest_runs'][number]

/** Let long identifiers wrap after `::`, `_` or `.` instead of mid-word. */
export function Breakable({ text }: { text: string }) {
  const parts = text.split(/(?<=::|_|\.)/)
  return (
    <>
      {parts.map((part, index) => (
        <Fragment key={index}>
          {part}
          {index < parts.length - 1 && <wbr />}
        </Fragment>
      ))}
    </>
  )
}

function ListCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-lg border border-slate-200 bg-white">
      <h2 className="border-b border-slate-200 px-4 py-3 text-sm font-semibold text-slate-900">{title}</h2>
      {children}
    </section>
  )
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="p-3">
      <EmptyState title={title} hint={hint} />
    </div>
  )
}

export function TopFailureGroups({ repoId, groups, days }: { repoId: number; groups: RepoSummary['top_failure_groups']; days: number }) {
  return (
    <ListCard title="Top failure groups">
      {groups.length === 0 ? (
        <Empty title="No open failure groups" hint={`No open group failed in the last ${days} days.`} />
      ) : (
        <ul className="divide-y divide-slate-100">
          {groups.map((group) => (
            <li key={group.id} className="space-y-1 px-4 py-3">
              <Link
                to={repoPath(repoId, 'failures') + `/${group.id}`}
                className="block font-medium break-words text-slate-900 hover:text-indigo-700 hover:underline"
              >
                {group.title}
              </Link>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
                <span>
                  {group.occurrences} {group.occurrences === 1 ? 'occurrence' : 'occurrences'}
                </span>
                <CategoryBadge
                  category={group.category}
                  source={group.category_source}
                  agreement={group.agreement}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </ListCard>
  )
}

export function TopFlakyTests({ repoId, tests }: { repoId: number; tests: RepoSummary['top_flaky_tests'] }) {
  return (
    <ListCard title="Top flaky tests">
      {tests.length === 0 ? (
        <Empty title="No flaky tests" hint="No test is currently scored as flaky." />
      ) : (
        <ul className="divide-y divide-slate-100">
          {tests.map((test) => (
            <li key={test.test_case_id} className="space-y-1 px-4 py-3">
              <Link
                to={testPath(repoId, test.test_case_id)}
                className="block font-mono text-sm break-words text-slate-900 hover:text-indigo-700 hover:underline"
              >
                <Breakable text={test.name} />
              </Link>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
                <span className="inline-flex items-center gap-1">
                  Flakiness {formatPercent(test.score)}
                  <InfoToggle label="How is “Flakiness” calculated?" align="left">
                    {FLAKINESS_EXPLANATION}
                  </InfoToggle>
                </span>
                <StatusBadge status={test.state === 'flaky' ? 'flaky' : test.state === 'failing' ? 'failing' : 'unknown'} />
                <span>{runsWithFailure(test.failures, test.runs)}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </ListCard>
  )
}

export function runStatus(run: Pick<Run, 'status' | 'conclusion'>): { status: Status; label?: string } {
  if (run.status !== 'completed') return { status: 'unknown', label: 'In progress' }
  if (run.conclusion === 'success') return { status: 'passing' }
  if (run.conclusion === 'failure' || run.conclusion === 'timed_out') return { status: 'failing' }
  const label = run.conclusion ? run.conclusion.charAt(0).toUpperCase() + run.conclusion.slice(1).replaceAll('_', ' ') : 'Unknown'
  return { status: 'unknown', label }
}

export function LatestRuns({ repoId, runs }: { repoId: number; runs: Run[] }) {
  return (
    <ListCard title="Latest runs">
      {runs.length === 0 ? (
        <Empty title="No runs yet" hint="Runs appear here after the first sync." />
      ) : (
        // One grid shared by every row (subgrid), so columns line up from row to row.
        // >= 768px: status | branch | time ago | duration | link, on one line.
        // < 768px: status | branch | link, with time ago and duration below the branch.
        <ul className="grid grid-cols-[auto_minmax(0,1fr)_auto] divide-y divide-slate-100 md:grid-cols-[auto_minmax(0,1fr)_auto_auto_auto]">
          {runs.map((run) => {
            const branch = run.branch ?? '(no branch)'
            return (
            <li
              key={run.id}
              className="col-span-full grid grid-cols-subgrid items-center gap-x-3 gap-y-1 px-4 py-3 text-sm"
            >
              <span className="col-start-1 row-start-1">
                <StatusBadge {...runStatus(run)} />
              </span>
              <Link
                to={runPath(repoId, run.id)}
                title={branch}
                className="col-start-2 row-start-1 truncate font-medium text-slate-900 hover:text-indigo-700 hover:underline"
              >
                {branch}
                <span className="sr-only">, run details</span>
              </Link>
              <span className="col-start-2 row-start-2 flex gap-3 text-slate-600 md:contents">
                <span className="whitespace-nowrap md:col-start-3 md:row-start-1">
                  {formatTimeAgo(run.started_at ?? run.created_at)}
                </span>
                <span className="whitespace-nowrap tabular-nums md:col-start-4 md:row-start-1 md:text-right">
                  {formatDuration(run.duration_seconds)}
                </span>
              </span>
              <a
                href={run.html_url}
                target="_blank"
                rel="noopener noreferrer"
                className="col-start-3 row-start-1 justify-self-end whitespace-nowrap text-indigo-700 underline hover:text-indigo-900 md:col-start-5"
              >
                View on GitHub<span className="sr-only"> (run {run.github_run_id}, opens in a new tab)</span>
              </a>
            </li>
            )
          })}
        </ul>
      )}
    </ListCard>
  )
}
