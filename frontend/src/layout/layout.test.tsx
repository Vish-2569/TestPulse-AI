import { screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { renderApp } from '../test/renderApp'
import { readyFixture, server } from '../test/server'

const MINUTE = 60_000

/** Answers like the API: 503 only when not ready (database or schema), else 200. */
function readiness(overrides: Parameters<typeof readyFixture>[0]) {
  const body = readyFixture(overrides)
  return () => HttpResponse.json(body, { status: body.ready ? 200 : 503 })
}

describe('API status indicator', () => {
  test('online when ready', async () => {
    renderApp('/repos/1')
    const status = await screen.findByText('API online')
    expect(status).not.toHaveAttribute('title')
  })

  test('degraded (200) when the worker is not checking in, with a tooltip saying so', async () => {
    const requests: number[] = []
    server.events.on('response:mocked', ({ request, response }) => {
      if (new URL(request.url).pathname === '/api/ready') requests.push(response.status)
    })
    server.use(http.get('/api/ready', readiness({ worker: { status: 'never_seen', last_seen_at: null } })))
    renderApp('/repos/1')
    const status = await screen.findByText('API degraded')
    expect(requests[0]).toBe(200)
    expect(status).toHaveAttribute('title', 'Background worker has never checked in')
    // The same problems for screen readers, which do not read tooltips.
    expect(status).toHaveTextContent('API degraded: Background worker has never checked in')
  })

  test('not ready (503) when the schema is outdated', async () => {
    server.use(
      http.get(
        '/api/ready',
        readiness({ schema: 'outdated', worker: { status: 'unknown', last_seen_at: null }, queue: null }),
      ),
    )
    renderApp('/repos/1')
    const status = await screen.findByText('API not ready')
    expect(status).toHaveAttribute('title', 'Database schema out of date (run: alembic upgrade head)')
    expect(screen.queryByText('API degraded')).not.toBeInTheDocument()
  })

  test('not ready (503) lists an unreachable database', async () => {
    server.use(
      http.get(
        '/api/ready',
        readiness({ database: 'unreachable', schema: 'unknown', worker: { status: 'unknown', last_seen_at: null }, queue: null }),
      ),
    )
    renderApp('/repos/1')
    expect(await screen.findByText('API not ready')).toHaveAttribute('title', 'Database unreachable')
  })

  test('offline when the API cannot be reached', async () => {
    server.use(http.get('/api/ready', () => HttpResponse.error()))
    renderApp('/repos/1')
    expect(await screen.findByText('API offline')).toBeInTheDocument()
  })
})

describe('worker banner', () => {
  test('is hidden while the worker checks in', async () => {
    renderApp('/repos/1')
    await screen.findByText('API online')
    expect(screen.queryByRole('region', { name: 'Background worker' })).not.toBeInTheDocument()
  })

  test('says when a stale worker last checked in and how to start it', async () => {
    const lastSeen = new Date(Date.now() - 12 * MINUTE).toISOString()
    server.use(http.get('/api/ready', readiness({ worker: { status: 'stale', last_seen_at: lastSeen } })))
    renderApp('/repos/1')
    const banner = await screen.findByRole('region', { name: 'Background worker' })
    expect(banner).toHaveTextContent(
      "The background worker hasn't checked in since 12 min ago. Data may be out of date. Start it with: python -m app.worker",
    )
    expect(within(banner).getByText('python -m app.worker').tagName).toBe('CODE')
  })

  test('covers a worker that never checked in', async () => {
    server.use(http.get('/api/ready', readiness({ worker: { status: 'never_seen', last_seen_at: null } })))
    renderApp('/repos/1')
    expect(await screen.findByRole('region', { name: 'Background worker' })).toHaveTextContent(
      "The background worker hasn't checked in yet. Data may be out of date.",
    )
  })

  test('can be dismissed', async () => {
    server.use(http.get('/api/ready', readiness({ worker: { status: 'never_seen', last_seen_at: null } })))
    const { user } = renderApp('/repos/1')
    const banner = await screen.findByRole('region', { name: 'Background worker' })
    await user.click(within(banner).getByRole('button', { name: 'Dismiss the worker warning' }))
    expect(screen.queryByRole('region', { name: 'Background worker' })).not.toBeInTheDocument()
    // The status indicator still says why the API is degraded.
    expect(screen.getByText('API degraded')).toBeInTheDocument()
  })

  test('is not shown when the database itself is down (the indicator covers that)', async () => {
    server.use(
      http.get(
        '/api/ready',
        readiness({ database: 'unreachable', schema: 'unknown', worker: { status: 'unknown', last_seen_at: null }, queue: null }),
      ),
    )
    renderApp('/repos/1')
    await screen.findByText('API not ready')
    expect(screen.queryByRole('region', { name: 'Background worker' })).not.toBeInTheDocument()
  })
})

describe('request ID in errors', () => {
  test('a failed page shows the request ID from the API and lets you copy it', async () => {
    server.use(
      http.get('/api/repos/:repoId/summary', () =>
        HttpResponse.json(
          { detail: 'Internal server error', request_id: 'req-from-body' },
          { status: 500, headers: { 'X-Request-ID': 'req-7f3a' } },
        ),
      ),
    )
    const { user } = renderApp('/repos/1')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not load the overview')
    expect(alert).toHaveTextContent('Request ID: req-7f3a')
    await user.click(within(alert).getByRole('button', { name: 'Copy request ID' }))
    expect(await navigator.clipboard.readText()).toBe('req-7f3a')
    expect(within(alert).getByRole('button', { name: 'Copy request ID' })).toHaveTextContent('Copied')
  })

  test('the body request_id is used when the header is missing', async () => {
    server.use(
      http.get('/api/repos/:repoId/summary', () =>
        HttpResponse.json({ detail: 'Internal server error', request_id: 'req-body-only' }, { status: 500 }),
      ),
    )
    renderApp('/repos/1')
    expect(await screen.findByRole('alert')).toHaveTextContent('Request ID: req-body-only')
  })

  test('no request ID line when the API never answered', async () => {
    server.use(http.get('/api/repos/:repoId/summary', () => HttpResponse.error()))
    renderApp('/repos/1')
    const alert = await screen.findByRole('alert')
    expect(alert).not.toHaveTextContent('Request ID')
  })
})
