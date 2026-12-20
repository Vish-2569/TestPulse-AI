import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import type { Health, Repo } from '../api/client'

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

export const defaultHandlers = [
  http.get('/api/health', () => HttpResponse.json(health)),
  http.get('/api/repos', () => HttpResponse.json(repos)),
]

/** No real backend: any request without a handler fails the test. */
export const server = setupServer(...defaultHandlers)
