import type { RepoSummary } from '../api/client'

const DAY_MS = 86_400_000

function isoDaysAgo(days: number, from = Date.now()): string {
  return new Date(from - days * DAY_MS).toISOString().slice(0, 10)
}

/** A realistic summary for `days`, relative to the current time so "time ago" text is stable. */
export function summaryFixture(days = 14, overrides: Partial<RepoSummary> = {}): RepoSummary {
  const now = Date.now()
  const trend = Array.from({ length: days }, (_, index) => {
    const offset = days - 1 - index
    return { date: isoDaysAgo(offset, now), passed: offset === 1 ? 3 : offset === 0 ? 1 : 0, failed: offset === 1 ? 1 : 0 }
  })
  return {
    repo_id: 1,
    days,
    default_branch: 'main',
    window_start: `${isoDaysAgo(days - 1, now)}T00:00:00Z`,
    run_success_rate: 0.8,
    runs_succeeded: 4,
    runs_failed: 1,
    median_run_duration_seconds: 102,
    open_failure_groups: 3,
    new_failure_groups: 1,
    flaky_tests: 2,
    failing_tests: 1,
    ai: { groups_with_analysis: 2, groups_compared: 2, agreement_rate: 0.5 },
    last_synced_at: new Date(now - 5 * 60_000).toISOString(),
    trend,
    top_failure_groups: [
      {
        id: 11,
        title: 'Failed: Timeout (>2.0s) from pytest-timeout.',
        kind: 'test',
        occurrences: 4,
        last_seen: new Date(now - 3_600_000).toISOString(),
        category: 'timeout',
        category_source: 'ai',
        agreement: true,
      },
      {
        id: 12,
        title: 'assert 4.5 == 6',
        kind: 'test',
        occurrences: 2,
        last_seen: new Date(now - 7_200_000).toISOString(),
        category: 'test_assertion',
        category_source: 'ai',
        agreement: false,
      },
      {
        id: 13,
        title: "ModuleNotFoundError: No module named 'babel'",
        kind: 'test',
        occurrences: 1,
        last_seen: null,
        category: 'dependency',
        category_source: 'rules',
        agreement: null,
      },
    ],
    top_flaky_tests: [
      { test_case_id: 21, name: 'tests.test_flaky::test_inventory_sync_is_flaky', score: 0.62, state: 'flaky', runs: 30, failures: 6 },
    ],
    latest_runs: [
      {
        id: 31,
        github_run_id: 50581763498,
        run_attempt: 1,
        workflow_name: 'CI',
        branch: 'main',
        status: 'completed',
        conclusion: 'failure',
        created_at: new Date(now - 3_600_000).toISOString(),
        started_at: new Date(now - 3_600_000).toISOString(),
        duration_seconds: 102,
        html_url: 'https://github.com/acme/shop/actions/runs/50581763498',
      },
      {
        id: 32,
        github_run_id: 50581763499,
        run_attempt: 2,
        workflow_name: 'CI',
        branch: 'feature/x',
        status: 'in_progress',
        conclusion: null,
        created_at: new Date(now - 60_000).toISOString(),
        started_at: null,
        duration_seconds: null,
        html_url: 'https://github.com/acme/shop/actions/runs/50581763499/attempts/2',
      },
    ],
    ...overrides,
  }
}

/** What a freshly connected repository returns: zeros, nulls and empty lists. */
export function emptySummaryFixture(days = 14): RepoSummary {
  const now = Date.now()
  return summaryFixture(days, {
    run_success_rate: null,
    runs_succeeded: 0,
    runs_failed: 0,
    median_run_duration_seconds: null,
    open_failure_groups: 0,
    new_failure_groups: 0,
    flaky_tests: 0,
    failing_tests: 0,
    ai: { groups_with_analysis: 0, groups_compared: 0, agreement_rate: null },
    last_synced_at: null,
    trend: Array.from({ length: days }, (_, index) => ({ date: isoDaysAgo(days - 1 - index, now), passed: 0, failed: 0 })),
    top_failure_groups: [],
    top_flaky_tests: [],
    latest_runs: [],
  })
}
