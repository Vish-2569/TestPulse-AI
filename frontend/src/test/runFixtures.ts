import { http, HttpResponse } from 'msw/http'
import type { Branch, RunDetail, RunFailure, RunItem, RunPage, RunVerdict } from '../api/client'

const HOUR = 3_600_000
const ago = (hours: number) => new Date(Date.now() - hours * HOUR).toISOString()
export const LONG_BRANCH = 'feature/a-very-long-branch-name-that-needs-truncating'

export function makeRun(runNumber: number, overrides: Partial<RunItem> = {}): RunItem {
  const githubRunId = 60_000 + runNumber
  return {
    id: 100 + runNumber,
    github_run_id: githubRunId,
    run_number: runNumber,
    run_attempt: 1,
    workflow_name: 'CI',
    branch: 'main',
    event: 'push',
    head_sha: `${runNumber.toString(16).padStart(7, '0')}${'a'.repeat(33)}`,
    short_sha: runNumber.toString(16).padStart(7, '0'),
    status: 'completed',
    conclusion: 'success',
    created_at: ago(30 - runNumber),
    started_at: ago(30 - runNumber),
    completed_at: ago(30 - runNumber),
    duration_seconds: 115,
    html_url: `https://github.com/acme/shop/actions/runs/${githubRunId}`,
    tests: { passed: 18, failed: 0, skipped: 0 },
    triage: { new: 0, regression: 0, known_flaky: 0, seen_before: 0 },
    ...overrides,
  }
}

/** 25 runs, newest first: #25 needs attention, #24 passed, #23 cancelled, #22 no tests, #21 flaky. */
export function runs(): RunItem[] {
  const special: Record<number, Partial<RunItem>> = {
    25: {
      conclusion: 'failure',
      short_sha: '847ad27',
      tests: { passed: 17, failed: 3, skipped: 2 },
      triage: { new: 1, regression: 1, known_flaky: 1, seen_before: 1 },
    },
    23: { conclusion: 'cancelled', tests: null },
    22: { conclusion: 'failure', event: 'schedule', tests: null },
    21: {
      conclusion: 'failure',
      tests: { passed: 17, failed: 1, skipped: 0 },
      triage: { new: 0, regression: 0, known_flaky: 1, seen_before: 0 },
    },
    20: { branch: LONG_BRANCH, event: 'pull_request' },
  }
  return Array.from({ length: 25 }, (_, index) => 25 - index).map((number) => makeRun(number, special[number]))
}

export const branches: Branch[] = [
  { name: 'main', runs: 24, last_run_at: ago(5), is_default: true },
  { name: LONG_BRANCH, runs: 1, last_run_at: ago(20), is_default: false },
]

function failure(overrides: Partial<RunFailure> & Pick<RunFailure, 'failure_id' | 'group_id' | 'triage'>): RunFailure {
  return {
    kind: 'test',
    title: `Failure ${overrides.group_id}`,
    test_id: null,
    test_name: null,
    variant: 'py3.12',
    group_occurrence_count: 2,
    group_first_seen_at: ago(48),
    group_status: 'open',
    is_first_occurrence: false,
    category: null,
    category_source: null,
    ...overrides,
  }
}

export const VERDICTS: Record<number, RunVerdict> = {
  125: {
    kind: 'needs_attention',
    text: '1 new, 1 regression, 1 seen before, 1 known flaky: investigate before merging.',
    failed_jobs: ['tests (3.12)'],
  },
  124: { kind: 'passed', text: 'All 18 tests passed.', failed_jobs: [] },
  121: {
    kind: 'all_known_flaky',
    text: 'The only failure is a known flaky test. A re-run will likely pass.',
    failed_jobs: ['tests (3.11)'],
  },
  122: {
    kind: 'no_test_data',
    text: 'No test results for this run (e.g. failed before tests ran). Failed jobs: build, lint.',
    failed_jobs: ['build', 'lint'],
  },
}

const FAILURES: Record<number, RunFailure[]> = {
  125: [
    failure({
      failure_id: 1,
      group_id: 12,
      triage: 'regression',
      title: 'assert 4.5 == 6',
      test_id: 22,
      test_name: 'tests.test_cart::test_discount_rounding',
      category: 'test_assertion',
      category_source: 'ai',
    }),
    failure({
      failure_id: 2,
      group_id: 11,
      triage: 'new',
      title: 'Failed: Timeout (>2.0s) from pytest-timeout.',
      test_id: 21,
      test_name: 'tests.test_flaky::test_inventory_sync_is_flaky',
      category: 'timeout',
      category_source: 'rules',
      is_first_occurrence: true,
    }),
    failure({
      failure_id: 3,
      group_id: 14,
      triage: 'known_flaky',
      test_id: 23,
      test_name: 'tests.test_shop::test_case_23',
      variant: 'py3.11',
    }),
    failure({
      failure_id: 4,
      group_id: 13,
      triage: 'seen_before',
      kind: 'job',
      title: "ModuleNotFoundError: No module named 'babel'",
      variant: 'tests (3.12)',
      category: 'dependency',
      category_source: 'rules',
    }),
  ],
  121: [failure({ failure_id: 5, group_id: 14, triage: 'known_flaky', test_id: 23, test_name: 'tests.test_shop::test_case_23' })],
}

export function makeRunDetail(runId: number): RunDetail | undefined {
  const run = runs().find((item) => item.id === runId)
  if (!run) return undefined
  const failed = run.conclusion === 'failure'
  return {
    ...run,
    jobs: run.tests
      ? [
          {
            id: runId * 10 + 1,
            run_id: runId,
            github_job_id: 800_000 + runId * 10 + 1,
            name: 'tests (3.11)',
            status: 'completed',
            conclusion: 'success',
            started_at: run.started_at,
            completed_at: run.completed_at,
            failed_step: null,
            duration_seconds: 62,
            html_url: `${run.html_url}/job/${800_000 + runId * 10 + 1}`,
          },
          {
            id: runId * 10 + 2,
            run_id: runId,
            github_job_id: 800_000 + runId * 10 + 2,
            name: 'tests (3.12)',
            status: 'completed',
            conclusion: failed ? 'failure' : 'success',
            started_at: run.started_at,
            completed_at: run.completed_at,
            failed_step: failed ? 'Run pytest' : null,
            duration_seconds: 75,
            html_url: `${run.html_url}/job/${800_000 + runId * 10 + 2}`,
          },
        ]
      : [],
    variants: run.tests
      ? [
          { variant: 'py3.11', passed: 9, failed: 0, skipped: 1, total: 10, duration_ms: 1500 },
          { variant: 'py3.12', passed: 8, failed: 3, skipped: 1, total: 12, duration_ms: 75_000 },
        ]
      : [],
    failures: FAILURES[runId] ?? [],
    verdict: VERDICTS[runId] ?? {
      kind: run.tests ? 'passed' : 'no_test_data',
      text: run.tests ? 'All 18 tests passed.' : 'No test results for this run (e.g. failed before tests ran).',
      failed_jobs: [],
    },
  }
}

export const runHandlers = [
  http.get('/api/repos/:repoId/runs', ({ request }) => {
    const params = new URL(request.url).searchParams
    const branch = params.get('branch')
    const conclusion = params.get('conclusion') ?? 'all'
    const event = params.get('event')
    const page = Number(params.get('page') ?? 1)
    const pageSize = Number(params.get('page_size') ?? 20)
    const matching = runs().filter(
      (run) =>
        (!branch || run.branch === branch) &&
        (conclusion === 'all' || run.conclusion === conclusion) &&
        (!event || run.event === event),
    )
    const body: RunPage = {
      items: matching.slice((page - 1) * pageSize, page * pageSize),
      total: matching.length,
      page,
      page_size: pageSize,
    }
    return HttpResponse.json(body)
  }),
  http.get('/api/repos/:repoId/branches', () => HttpResponse.json(branches)),
  http.get('/api/runs/:runId', ({ params }) => {
    const detail = makeRunDetail(Number(params.runId))
    return detail ? HttpResponse.json(detail) : HttpResponse.json({ detail: 'Workflow run not found' }, { status: 404 })
  }),
]
