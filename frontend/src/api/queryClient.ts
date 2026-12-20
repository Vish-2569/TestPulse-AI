import { QueryClient } from '@tanstack/react-query'
import { ApiError } from './client'

export const STALE_TIME_MS = 30_000

/** Retry once for transient failures (network, timeout, 5xx); never for 4xx or other errors. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (failureCount >= 1 || !(error instanceof ApiError)) return false
  return error.kind !== 'http' || error.status >= 500
}

export function createQueryClient(options: { retryDelay?: number } = {}): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: STALE_TIME_MS,
        retry: shouldRetry,
        ...(options.retryDelay === undefined ? {} : { retryDelay: options.retryDelay }),
      },
      mutations: { retry: false },
    },
  })
}
