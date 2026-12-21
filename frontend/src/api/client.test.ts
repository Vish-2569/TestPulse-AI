import { delay } from 'msw'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test, vi } from 'vitest'
import { readyFixture, server } from '../test/server'
import { api, ApiError, request, UNAUTHORIZED_EVENT } from './client'
import { shouldRetry } from './queryClient'

async function failure(promise: Promise<unknown>): Promise<ApiError> {
  const error = await promise.then(
    () => null,
    (caught: unknown) => caught,
  )
  expect(error).toBeInstanceOf(ApiError)
  return error as ApiError
}

describe('request', () => {
  test('returns parsed JSON from /api', async () => {
    expect(await api.repos.list()).toHaveLength(2)
    expect(await api.health()).toEqual({ status: 'ok', version: '0.1.0' })
  })

  test('sends JSON bodies', async () => {
    server.use(
      http.post('/api/echo', async ({ request: sent }) =>
        HttpResponse.json({ type: sent.headers.get('content-type'), body: await sent.json() }),
      ),
    )
    expect(await request('/echo', { method: 'POST', body: { a: 1 } })).toEqual({
      type: 'application/json',
      body: { a: 1 },
    })
  })

  test('a FastAPI error message becomes the ApiError message, with status and detail', async () => {
    server.use(
      http.get('/api/repos/99', () => HttpResponse.json({ detail: 'Repository not connected' }, { status: 404 })),
    )
    const error = await failure(request('/repos/99'))
    expect(error).toMatchObject({ status: 404, kind: 'http', detail: 'Repository not connected' })
    expect(error.message).toBe('Repository not connected')
    expect(error.isClientError).toBe(true)
  })

  test('validation details are kept and the message falls back to the status', async () => {
    const detail = [{ loc: ['query', 'limit'], msg: 'Input should be less than or equal to 200' }]
    server.use(http.get('/api/repos', () => HttpResponse.json({ detail }, { status: 422 })))
    const error = await failure(api.repos.list())
    expect(error.status).toBe(422)
    expect(error.detail).toEqual(detail)
    expect(error.message).toBe('Request failed with HTTP 422')
  })

  test('a non-JSON error body is kept as text', async () => {
    server.use(http.get('/api/health', () => new HttpResponse('Bad gateway', { status: 502 })))
    const error = await failure(api.health())
    expect(error).toMatchObject({ status: 502, detail: 'Bad gateway', message: 'Bad gateway' })
  })

  test('a network error becomes an ApiError with status 0', async () => {
    server.use(http.get('/api/health', () => HttpResponse.error()))
    const error = await failure(api.health())
    expect(error).toMatchObject({ status: 0, kind: 'network', message: 'Cannot reach the API' })
  })

  test('a request that takes too long becomes a timeout ApiError', async () => {
    server.use(
      http.get('/api/slow', async () => {
        await delay('infinite')
        return HttpResponse.json({})
      }),
    )
    const error = await failure(request('/slow', { timeoutMs: 50 }))
    expect(error).toMatchObject({ status: 0, kind: 'timeout' })
    expect(error.message).toBe('The API did not respond within 0.05 s')
  })

  test('cancellation by the caller is not reported as an API failure', async () => {
    server.use(
      http.get('/api/slow', async () => {
        await delay('infinite')
        return HttpResponse.json({})
      }),
    )
    const controller = new AbortController()
    const pending = request('/slow', { signal: controller.signal }).catch((error: unknown) => error)
    controller.abort()
    const error = await pending
    expect(error).not.toBeInstanceOf(ApiError)
    expect((error as Error).name).toBe('AbortError')
  })
})

describe('shouldRetry', () => {
  const network = new ApiError('Cannot reach the API', { status: 0, kind: 'network' })
  const timeout = new ApiError('slow', { status: 0, kind: 'timeout' })
  const serverError = new ApiError('boom', { status: 500, kind: 'http' })
  const notFound = new ApiError('missing', { status: 404, kind: 'http' })

  test('retries network errors, timeouts and 5xx once', () => {
    for (const error of [network, timeout, serverError]) {
      expect(shouldRetry(0, error)).toBe(true)
      expect(shouldRetry(1, error)).toBe(false)
    }
  })

  test('never retries 4xx or unexpected errors', () => {
    expect(shouldRetry(0, notFound)).toBe(false)
    expect(shouldRetry(0, new Error('bug'))).toBe(false)
  })
})

describe('request IDs and readiness', () => {
  test('an ApiError carries the X-Request-ID of the failed response', async () => {
    server.use(
      http.get('/api/boom', () =>
        HttpResponse.json(
          { detail: 'Internal server error', request_id: 'body-id' },
          { status: 500, headers: { 'X-Request-ID': 'header-id' } },
        ),
      ),
    )
    const error = await failure(request('/boom'))
    expect(error).toMatchObject({ status: 500, requestId: 'header-id', message: 'Internal server error' })
  })

  test('without the header, the body request_id is used; network errors have none', async () => {
    server.use(http.get('/api/boom', () => HttpResponse.json({ detail: 'x', request_id: 'body-id' }, { status: 500 })))
    expect((await failure(request('/boom'))).requestId).toBe('body-id')
    server.use(http.get('/api/boom', () => HttpResponse.error()))
    expect((await failure(request('/boom'))).requestId).toBeNull()
  })

  test('a 503 from /api/ready with checks is a readiness answer, not an error', async () => {
    const notReady = readyFixture({ schema: 'outdated' })
    expect(notReady).toMatchObject({ ready: false, status: 'not_ready' })
    server.use(http.get('/api/ready', () => HttpResponse.json(notReady, { status: 503 })))
    expect(await api.ready()).toEqual(notReady)
  })

  test('a 503 from /api/ready without checks is still an error', async () => {
    server.use(http.get('/api/ready', () => new HttpResponse('Service Unavailable', { status: 503 })))
    expect((await failure(api.ready())).status).toBe(503)
  })
})

describe('admin session plumbing', () => {
  test('requests include credentials; only state-changing ones send the CSRF header', async () => {
    const spy = vi.spyOn(globalThis, 'fetch')
    try {
      await api.repos.list()
      server.use(http.post('/api/auth/logout', () => HttpResponse.json({ authenticated: false, expires_at: null, admin_enabled: true })))
      await api.auth.logout()
      const [getCall, postCall] = spy.mock.calls.map(([, init]) => init as RequestInit)
      expect(getCall.credentials).toBe('include')
      expect((getCall.headers as Record<string, string>)['X-TestPulse-CSRF']).toBeUndefined()
      expect(postCall.credentials).toBe('include')
      expect((postCall.headers as Record<string, string>)['X-TestPulse-CSRF']).toBe('1')
    } finally {
      spy.mockRestore()
    }
  })

  test('a 429 carries Retry-After; a 401 on a write announces it, on a read it does not', async () => {
    server.use(
      http.post('/api/auth/login', () => HttpResponse.json({ detail: 'slow down' }, { status: 429, headers: { 'Retry-After': '42' } })),
      http.post('/api/repos/1/sync', () => HttpResponse.json({ detail: 'Sign in' }, { status: 401 })),
      http.get('/api/repos', () => HttpResponse.json({ detail: 'Sign in' }, { status: 401 })),
    )
    expect((await failure(api.auth.login('x'))).retryAfter).toBe(42)
    let announced = 0
    const listener = () => {
      announced += 1
    }
    window.addEventListener(UNAUTHORIZED_EVENT, listener)
    try {
      await failure(request('/repos/1/sync', { method: 'POST' }))
      await failure(api.repos.list())
    } finally {
      window.removeEventListener(UNAUTHORIZED_EVENT, listener)
    }
    expect(announced).toBe(1)
  })
})
