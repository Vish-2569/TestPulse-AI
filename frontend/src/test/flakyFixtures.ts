import { http, HttpResponse } from 'msw/http'
import type { FlakyEvidence, FlakyTest, FlakyTestPage, TestDetail, TestHistoryItem } from '../api/client'

const HOUR = 3_600_000
const ago = (hours: number) => new Date(Date.now() - hours * HOUR).toISOString()
const runUrl = (githubRunId: number) => `https://github.com/acme/shop/actions/runs/${githubRunId}`

export function makeFlakyTest(id: number, overrides: Partial<FlakyTest> = {}): FlakyTest {
  const name = overrides.name ?? `tests.test_shop::test_case_${id}`
  return {
    test_id: id,
    name,
    classname: name.split('::')[0],
    file: 'tests/test_shop.py',
    state: 'flaky',
    score: 0.5,
    runs: 20,
    failures: 4,
    failure_rate: 0.2,
    flips: 3,
    flip_rate: 0.16,
    last_failure_at: ago(5),
    failure_group_id: null,
    scored_at: ago(1),
    ...overrides,
  }
}

/** 25 scored tests: 22 flaky (two distinctive ones first), then one of each other state. */
export function flakyTests(): FlakyTest[] {
  return [
    makeFlakyTest(21, {
      name: 'tests.test_flaky::test_inventory_sync_is_flaky',
      score: 0.84,
      runs: 18,
      failures: 8,
      failure_rate: 8 / 18,
      flips: 6,
      flip_rate: 6 / 17,
      last_failure_at: ago(3),
      failure_group_id: 12,
    }),
    makeFlakyTest(22, { name: 'tests.test_cart::test_discount_rounding', score: 0.6, flips: 1, failures: 1, runs: 12 }),
    ...Array.from({ length: 20 }, (_, index) => makeFlakyTest(23 + index, { score: 0.4 - index / 100 })),
    makeFlakyTest(50, {
      name: 'tests.test_checkout::test_tax_total',
      state: 'failing',
      score: 0,
      runs: 10,
      failures: 10,
      failure_rate: 1,
      flips: 0,
      flip_rate: 0,
    }),
    makeFlakyTest(51, {
      name: 'tests.test_shop::test_home',
      state: 'stable',
      score: 0,
      failures: 0,
      failure_rate: 0,
      flips: 0,
      flip_rate: 0,
      last_failure_at: null,
    }),
    makeFlakyTest(52, {
      name: 'tests.test_new::test_brand_new',
      state: 'insufficient_data',
      score: 0,
      runs: 3,
      failures: 1,
      failure_rate: 1 / 3,
      flips: 1,
      flip_rate: 0.5,
    }),
  ]
}

const THRESHOLDS: FlakyEvidence['thresholds'] = {
  min_runs: 5,
  min_flips: 2,
  min_flip_rate: 0.1,
  min_failures: 2,
  window_runs: 30,
  failing_streak: 3,
}

const EVIDENCE: Record<number, FlakyEvidence> = {
  21: {
    branch: 'main',
    state: 'flaky',
    score: 0.84,
    runs: 17,
    failures: 8,
    flips: 4,
    flip_rate: 0.25,
    same_commit: [
      {
        sha: '219b7e9c0d1e2f3a4b5c6d7e8f9012345678abcd',
        short_sha: '219b7e9',
        passed: 2,
        failed: 1,
        run_numbers: [19, 20],
        runs: [
          {
            run_id: 119,
            run_number: 19,
            github_run_id: 7019,
            html_url: runUrl(7019),
            failed: false,
            results: [
              { variant: 'py3.11', status: 'passed' },
              { variant: 'py3.12', status: 'passed' },
            ],
          },
          {
            run_id: 120,
            run_number: 20,
            github_run_id: 7020,
            html_url: runUrl(7020),
            failed: true,
            results: [
              { variant: 'py3.11', status: 'error' },
              { variant: 'py3.12', status: 'skipped' },
            ],
          },
        ],
      },
    ],
    thresholds: THRESHOLDS,
    reasons: ['Passed and failed on commit 219b7e9', 'Flip rate 0.25 over 17 runs (4 flips)'],
  },
  50: {
    branch: 'main',
    state: 'failing',
    score: 0,
    runs: 10,
    failures: 10,
    flips: 0,
    flip_rate: 0,
    same_commit: [],
    thresholds: THRESHOLDS,
    reasons: ['Failed in each of the last 3 runs'],
  },
  51: {
    branch: 'main',
    state: 'stable',
    score: 0,
    runs: 20,
    failures: 0,
    flips: 0,
    flip_rate: 0,
    same_commit: [],
    thresholds: THRESHOLDS,
    reasons: [],
  },
  52: {
    branch: 'main',
    state: 'insufficient_data',
    score: 0,
    runs: 3,
    failures: 1,
    flips: 1,
    flip_rate: 0.5,
    same_commit: [],
    thresholds: THRESHOLDS,
    reasons: ['Only 3 runs (need 5)'],
  },
}

export function makeTestDetail(id: number, overrides: Partial<TestDetail> = {}): TestDetail {
  const listed = flakyTests().find((test) => test.test_id === id) ?? makeFlakyTest(id)
  const evidence = EVIDENCE[id] ?? EVIDENCE[51]
  const [classname, name] = listed.name.split('::')
  return {
    test_case_id: id,
    classname,
    name,
    full_name: listed.name,
    file: listed.file,
    repo: { id: 1, owner: 'acme', name: 'shop', default_branch: 'main' },
    total: 18,
    run_count: 9,
    passed: 10,
    failed: 7,
    error: 1,
    skipped: 0,
    pass_rate: 10 / 18,
    median_duration_ms: 40,
    p90_duration_ms: 1500,
    last_status: 'failed',
    last_run_at: ago(3),
    last_failed_at: ago(3),
    by_variant: [
      { variant: 'py3.11', total: 9, passed: 5, failed: 3, error: 1, skipped: 0, pass_rate: 5 / 9 },
      { variant: 'py3.12', total: 9, passed: 5, failed: 4, error: 0, skipped: 0, pass_rate: 5 / 9 },
    ],
    failure_group_id: listed.failure_group_id,
    flaky: {
      test_case_id: id,
      state: evidence.state,
      is_flaky: evidence.state === 'flaky',
      score: evidence.score,
      runs_considered: evidence.runs,
      failures: evidence.failures,
      flips: evidence.flips,
      flip_rate: evidence.flip_rate,
      same_commit_flaky_count: evidence.same_commit.length,
      flaky_commits: evidence.same_commit.map((commit) => commit.sha),
      reasons: evidence.reasons,
      computed_at: ago(1),
    },
    evidence,
    ...overrides,
  }
}

function result(
  runNumber: number,
  variant: string,
  status: TestHistoryItem['status'],
  durationMs: number | null,
  shortSha: string,
): TestHistoryItem {
  const githubRunId = 7000 + runNumber
  return {
    run_id: 100 + runNumber,
    github_run_id: githubRunId,
    run_number: runNumber,
    run_attempt: 1,
    html_url: runUrl(githubRunId),
    head_sha: `${shortSha}${'0'.repeat(33)}`,
    short_sha: shortSha,
    head_branch: 'main',
    run_created_at: ago(30 - runNumber),
    started_at: ago(30 - runNumber),
    variant,
    status,
    duration_ms: durationMs,
    failure_type: status === 'failed' ? 'AssertionError' : null,
    failure_message: status === 'failed' ? 'assert 4.5 == 6' : null,
  }
}

/** Runs #18–#21 on two variants, newest first; py3.12 did not run in #18. */
export function testHistory(): TestHistoryItem[] {
  return [
    result(21, 'py3.11', 'failed', 40, '847ad27'),
    result(21, 'py3.12', 'passed', 35, '847ad27'),
    result(20, 'py3.11', 'error', null, '219b7e9'),
    result(20, 'py3.12', 'skipped', 0, '219b7e9'),
    result(19, 'py3.11', 'passed', 38, '219b7e9'),
    result(19, 'py3.12', 'passed', 1500, '219b7e9'),
    result(18, 'py3.11', 'passed', 41, '5c0ffee'),
  ]
}

export const flakyHandlers = [
  http.get('/api/repos/:repoId/flaky-tests', ({ request }) => {
    const params = new URL(request.url).searchParams
    const state = params.get('state') ?? 'flaky'
    const q = params.get('q')?.toLowerCase()
    const page = Number(params.get('page') ?? 1)
    const pageSize = Number(params.get('page_size') ?? 20)
    const matching = flakyTests().filter(
      (test) => (state === 'all' || test.state === state) && (!q || test.name.toLowerCase().includes(q)),
    )
    const body: FlakyTestPage = {
      items: matching.slice((page - 1) * pageSize, page * pageSize),
      total: matching.length,
      page,
      page_size: pageSize,
    }
    return HttpResponse.json(body)
  }),
  http.get('/api/tests/:testId', ({ params }) => {
    const id = Number(params.testId)
    return flakyTests().some((test) => test.test_id === id)
      ? HttpResponse.json(makeTestDetail(id))
      : HttpResponse.json({ detail: 'Test not found' }, { status: 404 })
  }),
  http.get('/api/tests/:testId/history', ({ params }) =>
    HttpResponse.json(Number(params.testId) === 21 ? testHistory() : []),
  ),
]
