import type { components, paths } from './schema'

/** Every request goes to the same-origin API (Vite proxies /api to the backend in dev). */
export const API_BASE = '/api'
export const API_TIMEOUT_MS = 15_000

export type Health = paths['/api/health']['get']['responses'][200]['content']['application/json']
export type Ready = components['schemas']['ReadyOut']
export type AuthState = components['schemas']['AuthStateOut']
export type WorkerCheck = Ready['checks']['worker']
export type Repo = components['schemas']['RepoOut']
export type RepoSummary = components['schemas']['RepoSummaryOut']
export type SummaryWindow = components['schemas']['SummaryWindow']
export type FailureGroup = components['schemas']['FailureGroupOut']
export type FailureGroupPage = components['schemas']['FailureGroupPageOut']
export type FailureGroupDetail = components['schemas']['FailureGroupDetailOut']
export type OccurrencePage = components['schemas']['FailureOccurrencePageOut']
export type Occurrence = OccurrencePage['items'][number]
export type Analysis = components['schemas']['AIAnalysisOut']
export type AnalysisQueued = components['schemas']['AnalysisQueuedOut']
export type GroupStatus = components['schemas']['FailureGroupStatusIn']['status']
export type FailureGroupQuery = NonNullable<
  paths['/api/repos/{repo_id}/failure-groups']['get']['parameters']['query']
>
export type Category = NonNullable<FailureGroupQuery['category']>
export type FlakyTest = components['schemas']['FlakyTestItemOut']
export type FlakyTestPage = components['schemas']['FlakyTestPageOut']
export type FlakyState = FlakyTest['state']
export type FlakyTestQuery = NonNullable<paths['/api/repos/{repo_id}/flaky-tests']['get']['parameters']['query']>
export type TestDetail = components['schemas']['TestDetailOut']
export type FlakyEvidence = components['schemas']['FlakyEvidenceOut']
export type TestHistoryItem = components['schemas']['TestHistoryOut']
export type RunItem = components['schemas']['RunItemOut']
export type RunPage = components['schemas']['RunPageOut']
export type RunQuery = NonNullable<paths['/api/repos/{repo_id}/runs']['get']['parameters']['query']>
export type RunConclusionFilter = NonNullable<RunQuery['conclusion']>
export type RunDetail = components['schemas']['RunDetailOut']
export type RunFailure = components['schemas']['RunFailureOut']
export type TriageLabel = RunFailure['triage']
export type RunVerdict = components['schemas']['RunVerdictOut']
export type Branch = components['schemas']['BranchOut']

export type ApiErrorKind = 'http' | 'network' | 'timeout'

/** A failed API call. status is 0 when no HTTP response arrived (network error or timeout). */
export class ApiError extends Error {
  readonly status: number
  readonly kind: ApiErrorKind
  readonly detail: unknown
  /** The API's X-Request-ID for this failure, to quote when reporting it. */
  readonly requestId: string | null
  /** Seconds to wait before retrying (Retry-After on a 429). */
  readonly retryAfter: number | null

  constructor(
    message: string,
    options: {
      status: number
      kind: ApiErrorKind
      detail?: unknown
      requestId?: string | null
      retryAfter?: number | null
    },
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status
    this.kind = options.kind
    this.detail = options.detail ?? null
    this.requestId = options.requestId ?? null
    this.retryAfter = options.retryAfter ?? null
  }

  get isClientError(): boolean {
    return this.status >= 400 && this.status < 500
  }
}

/** Dispatched on window when a state-changing request gets 401: the dashboard asks to sign in. */
export const UNAUTHORIZED_EVENT = 'testpulse:unauthorized'
/** Required by the API on every state-changing request (cross-site forms cannot set it). */
export const CSRF_HEADER = 'X-TestPulse-CSRF'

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
    if (method !== 'GET') headers[CSRF_HEADER] = '1'
    const url = new URL(`${API_BASE}${path}`, window.location.origin)
    let response: Response
    try {
      response = await fetch(url, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
        // The admin session is an HttpOnly cookie; nothing about it is readable from JS.
        credentials: 'include',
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
      const bodyId = data && typeof data === 'object' && 'request_id' in data ? data.request_id : null
      const retryAfter = Number.parseInt(response.headers.get('Retry-After') ?? '', 10)
      if (response.status === 401 && method !== 'GET' && path !== '/auth/login') {
        window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT))
      }
      throw new ApiError(errorMessage(response.status, data), {
        status: response.status,
        kind: 'http',
        detail,
        requestId: response.headers.get('X-Request-ID') ?? (typeof bodyId === 'string' ? bodyId : null),
        retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
      })
    }
    return data as T
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', forwardAbort)
  }
}

function isReady(value: unknown): value is Ready {
  return Boolean(value && typeof value === 'object' && 'ready' in value && 'checks' in value)
}

function queryString(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const api = {
  health: (signal?: AbortSignal) => request<Health>('/health', { signal }),
  /** Readiness. A 503 still carries the per-check breakdown, so it is data, not an error. */
  ready: async (signal?: AbortSignal): Promise<Ready> => {
    try {
      return await request<Ready>('/ready', { signal })
    } catch (error) {
      if (error instanceof ApiError && error.status === 503 && isReady(error.detail)) return error.detail
      throw error
    }
  },
  auth: {
    me: (signal?: AbortSignal) => request<AuthState>('/auth/me', { signal }),
    login: (password: string) => request<AuthState>('/auth/login', { method: 'POST', body: { password } }),
    logout: () => request<AuthState>('/auth/logout', { method: 'POST' }),
  },
  repos: {
    list: (signal?: AbortSignal) => request<Repo[]>('/repos', { signal }),
    summary: (repoId: number, days: SummaryWindow, signal?: AbortSignal) =>
      request<RepoSummary>(`/repos/${repoId}/summary?days=${days}`, { signal }),
    branches: (repoId: number, signal?: AbortSignal) => request<Branch[]>(`/repos/${repoId}/branches`, { signal }),
  },
  runs: {
    list: (repoId: number, query: RunQuery, signal?: AbortSignal) =>
      request<RunPage>(`/repos/${repoId}/runs${queryString(query)}`, { signal }),
    detail: (runId: number, signal?: AbortSignal) => request<RunDetail>(`/runs/${runId}`, { signal }),
  },
  failureGroups: {
    list: (repoId: number, query: FailureGroupQuery, signal?: AbortSignal) =>
      request<FailureGroupPage>(`/repos/${repoId}/failure-groups${queryString(query)}`, { signal }),
    detail: (groupId: number, signal?: AbortSignal) =>
      request<FailureGroupDetail>(`/failure-groups/${groupId}`, { signal }),
    occurrences: (groupId: number, page: number, pageSize: number, signal?: AbortSignal) =>
      request<OccurrencePage>(
        `/failure-groups/${groupId}/occurrences${queryString({ page, page_size: pageSize })}`,
        { signal },
      ),
    analysis: (groupId: number, signal?: AbortSignal) =>
      request<Analysis>(`/failure-groups/${groupId}/analysis`, { signal }),
    requestAnalysis: (groupId: number) =>
      request<AnalysisQueued>(`/failure-groups/${groupId}/analysis`, { method: 'POST' }),
    setStatus: (groupId: number, status: GroupStatus) =>
      request<FailureGroup>(`/failure-groups/${groupId}`, { method: 'PATCH', body: { status } }),
  },
  flakyTests: {
    list: (repoId: number, query: FlakyTestQuery, signal?: AbortSignal) =>
      request<FlakyTestPage>(`/repos/${repoId}/flaky-tests${queryString(query)}`, { signal }),
  },
  tests: {
    detail: (testId: number, branch: string | undefined, signal?: AbortSignal) =>
      request<TestDetail>(`/tests/${testId}${queryString({ branch })}`, { signal }),
    history: (testId: number, limit: number, signal?: AbortSignal) =>
      request<TestHistoryItem[]>(`/tests/${testId}/history${queryString({ limit })}`, { signal }),
  },
}
