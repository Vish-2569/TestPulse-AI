import type { components, paths } from './schema'

/** Every request goes to the same-origin API (Vite proxies /api to the backend in dev). */
export const API_BASE = '/api'
export const API_TIMEOUT_MS = 15_000

export type Health = paths['/api/health']['get']['responses'][200]['content']['application/json']
export type Repo = components['schemas']['RepoOut']
export type RepoSummary = components['schemas']['RepoSummaryOut']
export type SummaryWindow = components['schemas']['SummaryWindow']

export type ApiErrorKind = 'http' | 'network' | 'timeout'

/** A failed API call. status is 0 when no HTTP response arrived (network error or timeout). */
export class ApiError extends Error {
  readonly status: number
  readonly kind: ApiErrorKind
  readonly detail: unknown

  constructor(message: string, options: { status: number; kind: ApiErrorKind; detail?: unknown }) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status
    this.kind = options.kind
    this.detail = options.detail ?? null
  }

  get isClientError(): boolean {
    return this.status >= 400 && this.status < 500
  }
}

export type RequestOptions = {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  body?: unknown
  /** Cancels the request, e.g. the signal TanStack Query passes to a query function. */
  signal?: AbortSignal
  timeoutMs?: number
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

function errorMessage(status: number, body: unknown): string {
  // FastAPI errors look like {"detail": "..."} or {"detail": [validation errors]}.
  const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : body
  if (typeof detail === 'string' && detail.trim()) return detail
  return `Request failed with HTTP ${status}`
}

/** One fetch wrapper for the whole app: JSON in and out, a timeout, and ApiError on failure. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal, timeoutMs = API_TIMEOUT_MS } = options
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const forwardAbort = () => controller.abort()
  signal?.addEventListener('abort', forwardAbort, { once: true })

  try {
    const headers: Record<string, string> = { Accept: 'application/json' }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const url = new URL(`${API_BASE}${path}`, window.location.origin)
    let response: Response
    try {
      response = await fetch(url, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      })
    } catch (error) {
      if (timedOut) {
        throw new ApiError(`The API did not respond within ${timeoutMs / 1000} s`, {
          status: 0,
          kind: 'timeout',
        })
      }
      // A cancellation by the caller is not an API failure; let the caller see the abort.
      if (signal?.aborted) throw error
      throw new ApiError('Cannot reach the API', { status: 0, kind: 'network', detail: String(error) })
    }

    const data = await readBody(response)
    if (!response.ok) {
      const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
      throw new ApiError(errorMessage(response.status, data), {
        status: response.status,
        kind: 'http',
        detail,
      })
    }
    return data as T
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', forwardAbort)
  }
}

export const api = {
  health: (signal?: AbortSignal) => request<Health>('/health', { signal }),
  repos: {
    list: (signal?: AbortSignal) => request<Repo[]>('/repos', { signal }),
    summary: (repoId: number, days: SummaryWindow, signal?: AbortSignal) =>
      request<RepoSummary>(`/repos/${repoId}/summary?days=${days}`, { signal }),
  },
}
