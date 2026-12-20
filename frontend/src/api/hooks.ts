import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type SummaryWindow } from './client'
import { queryKeys } from './queryKeys'

export const HEALTH_POLL_MS = 30_000

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => api.health(signal),
    // Show "offline" as soon as a check fails, then keep polling.
    retry: false,
    refetchInterval: HEALTH_POLL_MS,
  })
}

export function useRepos() {
  return useQuery({
    queryKey: queryKeys.repos.all,
    queryFn: ({ signal }) => api.repos.list(signal),
  })
}

export function useRepoSummary(repoId: number, days: SummaryWindow) {
  return useQuery({
    queryKey: queryKeys.repos.summary(repoId, days),
    queryFn: ({ signal }) => api.repos.summary(repoId, days, signal),
    // Keep the previous window on screen while the new one loads.
    placeholderData: keepPreviousData,
  })
}
