import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { renderApp } from './test/renderApp'
import { repos, server } from './test/server'

function heading(name: string | RegExp) {
  return screen.findByRole('heading', { level: 1, name })
}

describe('header', () => {
  test('lists repositories from the API', async () => {
    renderApp('/repos/1')
    const select = screen.getByRole('combobox', { name: 'Repository' })
    await within(select).findByRole('option', { name: 'acme/payments' })
    expect(within(select).getByRole('option', { name: 'acme/shop' })).toBeInTheDocument()
    expect(select).toHaveValue('1')
  })

  test.each([
    ['/repos/1', '/repos/2', 'Overview'],
    ['/repos/1/flaky', '/repos/2/flaky', 'Flaky tests'],
    ['/repos/1/runs', '/repos/2/runs', 'Runs'],
    // A detail page belongs to another repository, so switching opens the list tab.
    ['/repos/1/failures/11', '/repos/2/failures', 'Failure groups'],
  ])('switching repository from %s keeps the tab (%s)', async (start, expected, title) => {
    const { router, user } = renderApp(start)
    await screen.findByRole('option', { name: 'acme/payments' })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Repository' }), 'acme/payments')
    expect(router.state.location.pathname).toBe(expected)
    // Wait for repository 2's own page: the same heading is also on repository 1's page, which
    // stays mounted until the route change commits.
    expect(await screen.findByText('acme/payments', { selector: 'p' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: title })).toBeInTheDocument()
  })

  test('shows "API online" when /api/ready says ready', async () => {
    renderApp('/repos/1')
    expect(await screen.findByText('API online')).toBeInTheDocument()
  })

  test.each([
    ['an HTTP 502 without readiness checks', () => new HttpResponse('Bad gateway', { status: 502 })],
    ['a network error', () => HttpResponse.error()],
  ])('shows "API offline" on %s from /api/ready', async (_, response) => {
    server.use(http.get('/api/ready', response))
    renderApp('/repos/1')
    expect(await screen.findByText('API offline')).toBeInTheDocument()
    expect(screen.queryByText('API online')).not.toBeInTheDocument()
  })

  test('the active tab has aria-current="page"', async () => {
    renderApp('/repos/1/flaky')
    await heading('Flaky tests')
    const nav = screen.getByRole('navigation', { name: 'Repository sections' })
    expect(within(nav).getByRole('link', { name: 'Flaky tests' })).toHaveAttribute('aria-current', 'page')
    for (const name of ['Overview', 'Failures', 'Runs']) {
      expect(within(nav).getByRole('link', { name })).not.toHaveAttribute('aria-current')
    }
  })

  test('a detail page highlights its list tab, and Overview only matches exactly', async () => {
    renderApp('/repos/1/failures/11')
    await heading('Failed: Timeout (>2.0s) from pytest-timeout.')
    const nav = screen.getByRole('navigation', { name: 'Repository sections' })
    expect(within(nav).getByRole('link', { name: 'Failures' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: 'Overview' })).not.toHaveAttribute('aria-current')
  })
})

describe('routing', () => {
  test('/ redirects to the first repository', async () => {
    const { router } = renderApp('/')
    expect(await heading('Overview')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/repos/${repos[0].id}`)
  })

  test('/ shows an empty state when no repository is connected', async () => {
    server.use(http.get('/api/repos', () => HttpResponse.json([])))
    const { router } = renderApp('/')
    expect(await screen.findByRole('heading', { name: 'No repositories' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/')
    expect(screen.queryByRole('navigation', { name: 'Repository sections' })).not.toBeInTheDocument()
  })

  test.each([
    ['/repos/1', 'Overview'],
    ['/repos/1/failures', 'Failure groups'],
    ['/repos/1/failures/11', 'Failed: Timeout (>2.0s) from pytest-timeout.'],
    ['/repos/1/flaky', 'Flaky tests'],
    ['/repos/1/runs', 'Runs'],
  ])('%s renders its page', async (path, title) => {
    renderApp(path)
    expect(await heading(title)).toBeInTheDocument()
    expect(screen.getByRole('main')).toContainElement(screen.getByRole('heading', { level: 1 }))
  })

  test('an unknown route shows Not found with a link home', async () => {
    renderApp('/does/not/exist')
    expect(await heading('Page not found')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to home' })).toHaveAttribute('href', '/')
  })

  test('an unknown repository id shows a not-found state', async () => {
    renderApp('/repos/999/flaky')
    expect(await screen.findByRole('heading', { name: 'Repository not found' })).toBeInTheDocument()
  })
})

describe('errors', () => {
  test('a 500 shows ErrorState after one retry, and Retry refetches', async () => {
    let calls = 0
    server.use(
      http.get('/api/repos', () => {
        calls += 1
        return calls <= 2 ? HttpResponse.json({ detail: 'boom' }, { status: 500 }) : HttpResponse.json(repos)
      }),
    )
    const { user, router } = renderApp('/')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not load repositories')
    expect(alert).toHaveTextContent('boom (HTTP 500)')
    expect(calls).toBe(2)

    await user.click(within(alert).getByRole('button', { name: 'Retry' }))
    expect(await heading('Overview')).toBeInTheDocument()
    expect(calls).toBe(3)
    expect(router.state.location.pathname).toBe('/repos/1')
  })

  test('a 404 is not retried', async () => {
    let calls = 0
    server.use(
      http.get('/api/repos', () => {
        calls += 1
        return HttpResponse.json({ detail: 'Not Found' }, { status: 404 })
      }),
    )
    renderApp('/')
    expect(await screen.findByRole('alert')).toHaveTextContent('Not Found (HTTP 404)')
    await waitFor(() => expect(calls).toBe(1))
    expect(calls).toBe(1)
  })
})
