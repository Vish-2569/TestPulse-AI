import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { LONG_BRANCH } from '../../test/runFixtures'
import { renderApp } from '../../test/renderApp'
import { server } from '../../test/server'

const LIST = '/repos/1/runs'

/** Query strings of every list request, in order, without the fixed page_size. */
function recordListRequests() {
  const requests: string[] = []
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/repos/1/runs') {
      url.searchParams.delete('page_size')
      requests.push(url.searchParams.toString())
    }
  })
  return requests
}

async function renderList(path = LIST) {
  const view = renderApp(path)
  await screen.findByRole('heading', { level: 1, name: 'Runs' })
  await screen.findByRole('list', { name: 'Runs' }).catch(() => null)
  return view
}

function row(name: string) {
  return screen.getByRole('link', { name }).closest('li')!
}

describe('runs list', () => {
  test('rows show status, number, workflow, branch, commit, event, time, duration, tests and triage', async () => {
    await renderList()
    const first = row('#25 CI')
    expect(within(first).getByRole('link', { name: '#25 CI' })).toHaveAttribute('href', '/repos/1/runs/125')
    expect(first).toHaveTextContent('Failing')
    expect(first).toHaveTextContent('main')
    expect(within(first).getByText('847ad27')).toHaveClass('font-mono')
    expect(first).toHaveTextContent('push')
    expect(first).toHaveTextContent('Started 5 h ago')
    expect(first).toHaveTextContent('1m 55s')
    expect(first).toHaveTextContent('17 passed · 3 failed · 2 skipped')
    const chips = within(first).getByRole('list', { name: 'Triage' })
    expect(within(chips).getAllByRole('listitem').map((chip) => chip.textContent)).toEqual([
      '↺1 regression',
      '+1 new',
      '~1 known flaky',
      '•1 seen before',
    ])
    const flaky = row('#21 CI')
    expect(flaky).toHaveTextContent('17 passed · 1 failed')
    expect(flaky).not.toHaveTextContent('skipped')
    expect(within(within(flaky).getByRole('list', { name: 'Triage' })).getAllByRole('listitem')).toHaveLength(1)
    expect(row('#22 CI')).toHaveTextContent('No test results')
    expect(within(row('#24 CI')).queryByRole('list', { name: 'Triage' })).not.toBeInTheDocument()
    expect(row('#23 CI')).toHaveTextContent('Cancelled')
    // Long branch names are truncated with the full name in the title.
    const branch = within(row('#20 CI')).getByText(LONG_BRANCH)
    expect(branch).toHaveAttribute('title', LONG_BRANCH)
    expect(branch).toHaveClass('truncate')
  })

  test('the branch filter lists branches from the API and updates the URL and request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList(`${LIST}?page=2`)
    const select = screen.getByLabelText('Branch')
    await within(select).findByRole('option', { name: 'main (24)' })
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'All branches',
      'main (24)',
      `${LONG_BRANCH} (1)`,
    ])
    await user.selectOptions(select, `${LONG_BRANCH} (1)`)
    expect(router.state.location.search).toBe(`?branch=${encodeURIComponent(LONG_BRANCH)}`)
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('listitem')).toHaveLength(1))
    expect(requests.at(-1)).toBe(`branch=${encodeURIComponent(LONG_BRANCH)}&conclusion=all&page=1`)
  })

  test('conclusion and event filters update the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    expect(requests).toEqual(['conclusion=all&page=1'])
    await user.selectOptions(screen.getByLabelText('Conclusion'), 'Failure')
    expect(router.state.location.search).toBe('?conclusion=failure')
    await waitFor(() => expect(requests.at(-1)).toBe('conclusion=failure&page=1'))
    await user.selectOptions(screen.getByLabelText('Event'), 'schedule')
    expect(router.state.location.search).toBe('?conclusion=failure&event=schedule')
    await waitFor(() => expect(requests.at(-1)).toBe('conclusion=failure&event=schedule&page=1'))
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('listitem')).toHaveLength(1))
    expect(screen.getByRole('link', { name: '#22 CI' })).toBeInTheDocument()
  })

  test('pagination updates the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    const pages = screen.getByRole('navigation', { name: 'Run pages' })
    expect(pages).toHaveTextContent('Showing 1–20 of 25 · page 1 of 2')
    await user.click(within(pages).getByRole('button', { name: 'Next' }))
    expect(router.state.location.search).toBe('?page=2')
    await waitFor(() => expect(screen.getByRole('navigation', { name: 'Run pages' })).toHaveTextContent('Showing 21–25 of 25'))
    expect(requests.at(-1)).toBe('conclusion=all&page=2')
  })

  test('filters that match nothing offer "Clear filters"', async () => {
    const { user, router } = renderApp(`${LIST}?conclusion=cancelled&event=schedule`)
    expect(await screen.findByRole('heading', { name: 'No runs match these filters' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(router.state.location.search).toBe('')
    expect(await screen.findByRole('link', { name: '#25 CI' })).toBeInTheDocument()
  })

  test('a repository without runs says so', async () => {
    server.use(http.get('/api/repos/:repoId/runs', () => HttpResponse.json({ items: [], total: 0, page: 1, page_size: 20 })))
    renderApp(LIST)
    expect(await screen.findByRole('heading', { name: 'No runs yet' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument()
  })
})

async function renderRun(id: number) {
  const view = renderApp(`/repos/1/runs/${id}`)
  await screen.findByRole('region', { name: 'Run summary' })
  return view
}

describe('run detail', () => {
  test('the header shows number, status, workflow, branch, commit, event, started, duration and GitHub link', async () => {
    await renderRun(125)
    const header = screen.getByRole('region', { name: 'Run summary' })
    expect(within(header).getByRole('heading', { level: 1, name: '#25' })).toBeInTheDocument()
    expect(header).toHaveTextContent('Failing')
    expect(header).toHaveTextContent('CI')
    const value = (term: string) =>
      [...header.querySelectorAll('dt')].find((dt) => dt.textContent === term)?.nextElementSibling?.textContent
    expect(value('Branch')).toBe('main')
    expect(value('Commit')).toBe('847ad27')
    expect(value('Event')).toBe('push')
    expect(value('Started')).toBe('5 h ago')
    expect(value('Duration')).toBe('1m 55s')
    const github = within(header).getByRole('link', { name: /View on GitHub/ })
    expect(github).toHaveAttribute('href', 'https://github.com/acme/shop/actions/runs/60025')
    expect(github).toHaveAttribute('target', '_blank')
    expect(github).toHaveAttribute('rel', 'noopener noreferrer')
  })

  test.each([
    [
      124,
      'passed',
      'Passed',
      '✓',
      'All 18 tests passed.',
    ],
    [
      121,
      'all_known_flaky',
      'Only known flaky failures',
      '~',
      'The only failure is a known flaky test. A re-run will likely pass.',
    ],
    [
      125,
      'needs_attention',
      'Needs attention',
      '!',
      '1 new, 1 regression, 1 seen before, 1 known flaky: investigate before merging.',
    ],
    [
      122,
      'no_test_data',
      'No test data',
      '?',
      'No test results for this run (e.g. failed before tests ran). Failed jobs: build, lint.',
    ],
  ])('run %i shows the %s verdict with a heading, icon and text', async (id, kind, title, icon, text) => {
    await renderRun(id)
    const banner = screen.getByRole('region', { name: title })
    expect(banner).toHaveAttribute('data-kind', kind)
    expect(within(banner).getByTestId('verdict-icon')).toHaveTextContent(icon)
    expect(within(banner).getByTestId('verdict-icon')).toHaveAttribute('aria-hidden', 'true')
    expect(banner).toHaveTextContent(text)
    expect(banner.textContent?.toLowerCase()).not.toContain('safe')
  })

  test('failures show triage and category badges and link to the test and the failure group', async () => {
    const { user, router } = await renderRun(125)
    const failures = screen.getByRole('list', { name: 'Failures' })
    const items = within(failures).getAllByRole('listitem')
    expect(items.map((item) => item.textContent?.match(/Regression|New|Known flaky|Seen before/)?.[0])).toEqual([
      'Regression',
      'New',
      'Known flaky',
      'Seen before',
    ])
    expect(items[0]).toHaveTextContent('test assertion')
    expect(items[0]).toHaveTextContent('AI')
    expect(within(items[0]).getByRole('link', { name: 'tests.test_cart::test_discount_rounding' })).toHaveAttribute(
      'href',
      '/repos/1/tests/22',
    )
    expect(within(items[0]).getByRole('link', { name: 'assert 4.5 == 6' })).toHaveAttribute('href', '/repos/1/failures/12')
    // A job failure has no test to link to, only its group.
    expect(within(items[3]).getAllByRole('link')).toHaveLength(1)
    expect(within(items[3]).getByRole('link', { name: "ModuleNotFoundError: No module named 'babel'" })).toHaveAttribute(
      'href',
      '/repos/1/failures/13',
    )
    await user.click(within(items[1]).getByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' }))
    expect(router.state.location.pathname).toBe('/repos/1/tests/21')
  })

  test('jobs link to GitHub in a new tab, and the per-variant summary is a table', async () => {
    await renderRun(125)
    const jobs = screen.getByRole('list', { name: 'Jobs' })
    const links = within(jobs).getAllByRole('link')
    expect(links.map((link) => link.textContent)).toEqual(['tests (3.11)', 'tests (3.12)'])
    for (const link of links) {
      expect(link).toHaveAttribute('target', '_blank')
      expect(link).toHaveAttribute('rel', 'noopener noreferrer')
      expect(link.getAttribute('href')).toMatch(/^https:\/\/github\.com\/acme\/shop\/actions\/runs\/60025\/job\/\d+$/)
    }
    expect(jobs).toHaveTextContent('Failed at “Run pytest”')
    const table = screen.getByRole('table', { name: 'Test results per variant' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((tableRow) => [...tableRow.children].map((cell) => cell.textContent))).toEqual([
      ['py3.11', '9', '0', '1', '10', '1.5 s'],
      ['py3.12', '8', '3', '1', '12', '1m 15s'],
    ])
  })

  test('an unknown run shows "Run not found" with a link back', async () => {
    renderApp('/repos/1/runs/999')
    expect(await screen.findByRole('heading', { name: 'Run not found' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to runs' })).toHaveAttribute('href', '/repos/1/runs')
  })

  test('the run page highlights the Runs tab', async () => {
    await renderRun(124)
    const nav = screen.getByRole('navigation', { name: 'Repository sections' })
    expect(within(nav).getByRole('link', { name: 'Runs' })).toHaveAttribute('aria-current', 'page')
  })
})
