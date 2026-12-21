/** Every TanStack Query key in one place, so invalidation always targets the right data. */
export const queryKeys = {
  health: ['health'] as const,
  ready: ['ready'] as const,
  auth: ['auth', 'me'] as const,
  repos: {
    all: ['repos'] as const,
    detail: (repoId: number) => ['repos', repoId] as const,
    summary: (repoId: number, days: number) => ['repos', repoId, 'summary', days] as const,
    /** Every window of one repository's summary, for invalidation. */
    summaries: (repoId: number) => ['repos', repoId, 'summary'] as const,
    branches: (repoId: number) => ['repos', repoId, 'branches'] as const,
  },
  runs: {
    list: (repoId: number, query: object) => ['runs', 'list', repoId, query] as const,
    detail: (runId: number) => ['runs', 'detail', runId] as const,
  },
  flakyTests: {
    list: (repoId: number, query: object) => ['flaky-tests', 'list', repoId, query] as const,
  },
  tests: {
    detail: (testId: number, branch?: string) => ['tests', 'detail', testId, branch ?? null] as const,
    history: (testId: number, limit: number) => ['tests', 'history', testId, limit] as const,
  },
  failureGroups: {
    all: ['failure-groups'] as const,
    list: (repoId: number, query: object) => ['failure-groups', 'list', repoId, query] as const,
    detail: (groupId: number) => ['failure-groups', 'detail', groupId] as const,
    occurrences: (groupId: number, page: number) => ['failure-groups', 'occurrences', groupId, page] as const,
    analysis: (groupId: number) => ['failure-groups', 'analysis', groupId] as const,
  },
}
