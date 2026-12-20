/** Every TanStack Query key in one place, so invalidation always targets the right data. */
export const queryKeys = {
  health: ['health'] as const,
  repos: {
    all: ['repos'] as const,
    detail: (repoId: number) => ['repos', repoId] as const,
    summary: (repoId: number, days: number) => ['repos', repoId, 'summary', days] as const,
  },
}
