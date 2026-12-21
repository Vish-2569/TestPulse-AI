import { keepPreviousData, useQuery } from '@tanstack/react-query'
import {
  api,
  ApiError,
  type FailureGroupQuery,
  type FlakyTestQuery,
  type RunQuery,
  type SummaryWindow,
} from './client'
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

/** Readiness drives the header status and the worker banner (one shared, polled query). */
export function useReady() {
  return useQuery({
    queryKey: queryKeys.ready,
    queryFn: ({ signal }) => api.ready(signal),
    retry: false,
    refetchInterval: HEALTH_POLL_MS,
  })
}

/** Whether this browser holds an admin session (and whether the server allows admins at all). */
export function useAuth() {
  return useQuery({
    queryKey: queryKeys.auth,
    queryFn: ({ signal }) => api.auth.me(signal),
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

export const OCCURRENCES_PAGE_SIZE = 20

export function useFailureGroups(repoId: number, query: FailureGroupQuery) {
  return useQuery({
    queryKey: queryKeys.failureGroups.list(repoId, query),
    queryFn: ({ signal }) => api.failureGroups.list(repoId, query, signal),
    placeholderData: keepPreviousData,
  })
}

export function useFailureGroup(groupId: number) {
  return useQuery({
    queryKey: queryKeys.failureGroups.detail(groupId),
    queryFn: ({ signal }) => api.failureGroups.detail(groupId, signal),
  })
}

export function useOccurrences(groupId: number, page: number) {
  return useQuery({
    queryKey: queryKeys.failureGroups.occurrences(groupId, page),
    queryFn: ({ signal }) => api.failureGroups.occurrences(groupId, page, OCCURRENCES_PAGE_SIZE, signal),
    placeholderData: keepPreviousData,
  })
}

/** The preferred analysis, or null when the group has none yet (the API answers 404). */
export function useAnalysis(groupId: number) {
  return useQuery({
    queryKey: queryKeys.failureGroups.analysis(groupId),
    queryFn: async ({ signal }) => {
      try {
        return await api.failureGroups.analysis(groupId, signal)
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },
  })
}

/** Results per variant shown in the run history (about 30 runs of two variants). */
export const HISTORY_LIMIT = 60

export function useFlakyTests(repoId: number, query: FlakyTestQuery) {
  return useQuery({
    queryKey: queryKeys.flakyTests.list(repoId, query),
    queryFn: ({ signal }) => api.flakyTests.list(repoId, query, signal),
    placeholderData: keepPreviousData,
  })
}

/** Statistics on `branch` (the page passes the default branch, where the verdict is made). */
export function useTestDetail(testId: number, branch: string) {
  return useQuery({
    queryKey: queryKeys.tests.detail(testId, branch),
    queryFn: ({ signal }) => api.tests.detail(testId, branch, signal),
  })
}

export function useTestHistory(testId: number) {
  return useQuery({
    queryKey: queryKeys.tests.history(testId, HISTORY_LIMIT),
    queryFn: ({ signal }) => api.tests.history(testId, HISTORY_LIMIT, signal),
  })
}


export function useRuns(repoId: number, query: RunQuery) {
  return useQuery({
    queryKey: queryKeys.runs.list(repoId, query),
    queryFn: ({ signal }) => api.runs.list(repoId, query, signal),
    placeholderData: keepPreviousData,
  })
}

export function useRun(runId: number) {
  return useQuery({
    queryKey: queryKeys.runs.detail(runId),
    queryFn: ({ signal }) => api.runs.detail(runId, signal),
  })
}

export function useBranches(repoId: number) {
  return useQuery({
    queryKey: queryKeys.repos.branches(repoId),
    queryFn: ({ signal }) => api.repos.branches(repoId, signal),
  })
}
