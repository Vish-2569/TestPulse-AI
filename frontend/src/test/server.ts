import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import type { Health, Ready, Repo } from '../api/client'
import { failureHandlers } from './failureFixtures'
import { flakyHandlers } from './flakyFixtures'
import { runHandlers } from './runFixtures'
import { summaryFixture } from './fixtures'

export const repos: Repo[] = [
  {
    id: 1,
    github_id: 1001,
    owner: 'acme',
    name: 'shop',
    default_branch: 'main',
    connected_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 2,
    github_id: 1002,
    owner: 'acme',
    name: 'payments',
    default_branch: 'main',
    connected_at: '2026-01-02T00:00:00Z',
  },
]

const health: Health = { status: 'ok', version: '0.1.0' }

export function readyFixture(overrides: Partial<Ready['checks']> = {}): Ready {
  const checks: Ready['checks'] = {
    database: 'ok',
    schema: 'ok',
    worker: {
      status: 'ok',
      last_seen_at: new Date(Date.now() - 10_000).toISOString(),
      age_seconds: 10,
      worker_id: 'w-1',
      hostname: 'laptop',
      pid: 4242,
      stopped: false,
    },
    queue: { queued: 0, running: 0, failed: 0, oldest_queued_age_seconds: null },
    ...overrides,
  }
  // Same rule as the API: only the database and schema decide readiness (and the 503).
  const ready = checks.database === 'ok' && checks.schema === 'ok'
  const status = !ready ? 'not_ready' : checks.worker.status === 'ok' ? 'ok' : 'degraded'
  return { ready, status, checks }
}

export const defaultHandlers = [
  http.get('/api/health', () => HttpResponse.json(health)),
  http.get('/api/ready', () => HttpResponse.json(readyFixture())),
  http.get('/api/repos', () => HttpResponse.json(repos)),
  http.get('/api/repos/:repoId/summary', ({ request, params }) => {
    const days = Number(new URL(request.url).searchParams.get('days') ?? 14)
    return HttpResponse.json(summaryFixture(days, { repo_id: Number(params.repoId) }))
  }),
  ...failureHandlers,
  ...flakyHandlers,
  ...runHandlers,
]

/** No real backend: any request without a handler fails the test. */
export const server = setupServer(...defaultHandlers)
