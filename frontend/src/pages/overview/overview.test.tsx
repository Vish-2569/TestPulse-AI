import { screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { emptySummaryFixture, summaryFixture } from '../../test/fixtures'
import { renderApp } from '../../test/renderApp'
import { server } from '../../test/server'

function tile(name: string) {
  return screen.getByRole('region', { name })
}

async function renderOverview(path = '/repos/1') {
  const view = renderApp(path)
  await screen.findByRole('region', { name: 'Run success rate' })
  return view
}

function recordSummaryRequests() {
  const requested: string[] = []
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/summary')) requested.push(url.searchParams.get('days') ?? '')
  })
  return requested
}

describe('KPI tiles', () => {
  test('show formatted values and the "x of y" counts', async () => {
    await renderOverview()
    expect(tile('Run success rate')).toHaveTextContent('80%')
    expect(tile('Run success rate')).toHaveTextContent('4 of 5 runs')
    expect(tile('Open failure groups')).toHaveTextContent('3')
    expect(tile('Open failure groups')).toHaveTextContent('1 new')
    expect(tile('Flaky tests')).toHaveTextContent('2')
    expect(tile('Flaky tests')).toHaveTextContent('1 failing')
    expect(tile('Median CI duration')).toHaveTextContent('1m 42s')
    expect(screen.getByText('Last synced 5 min ago')).toBeInTheDocument()
  })

  test('each tile explains its calculation behind "?"', async () => {
    const { user } = await renderOverview()
    const toggle = within(tile('Run success rate')).getByText('?')
    expect(toggle).toHaveAccessibleName('How is “Run success rate” calculated?')
    await user.click(toggle)
    expect(toggle.closest('details')).toHaveAttribute('open')
    expect(tile('Run success rate')).toHaveTextContent(
      'Successful ÷ (successful + failed) completed workflow runs on main in the last 14 days. Cancelled and skipped runs are not counted.',
    )
  })

  test('null values show "—" and "No data yet"', async () => {
    server.use(http.get('/api/repos/:repoId/summary', () => HttpResponse.json(emptySummaryFixture(14))))
    await renderOverview()
    for (const name of ['Run success rate', 'Median CI duration']) {
      expect(tile(name)).toHaveTextContent('—')
      expect(tile(name)).toHaveTextContent('No data yet')
    }
    expect(tile('Open failure groups')).toHaveTextContent('0')
    expect(screen.getByText('Not synced yet')).toBeInTheDocument()
  })
})

describe('window selector', () => {
  test('reads ?days from the URL', async () => {
    const requested = recordSummaryRequests()
    await renderOverview('/repos/1?days=30')
    expect(screen.getByRole('radio', { name: '30 days' })).toBeChecked()
    expect(requested).toEqual(['30'])
  })

  test('an invalid ?days falls back to 14', async () => {
    const requested = recordSummaryRequests()
    await renderOverview('/repos/1?days=10')
    expect(screen.getByRole('radio', { name: '14 days' })).toBeChecked()
    expect(requested).toEqual(['14'])
  })

  test('changing the window updates the URL and refetches', async () => {
    const requested = recordSummaryRequests()
    const { user, router } = await renderOverview()
    await user.click(screen.getByRole('radio', { name: '7 days' }))
    expect(router.state.location.search).toBe('?days=7')
    expect(await screen.findByRole('img', { name: /over the last 7 days/ })).toBeInTheDocument()
    expect(requested).toEqual(['14', '7'])
    expect(screen.getByRole('radio', { name: '7 days' })).toBeChecked()
  })
})

describe('trend chart', () => {
  test('has an aria-label summary and a hidden table with the same data', async () => {
    await renderOverview()
    expect(
      screen.getByRole('img', {
        name: /^Completed runs per day on main over the last 14 days: 4 passed, 1 failed\. Busiest day \d+ \w+ with 4 runs\.$/,
      }),
    ).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Completed runs per day on main' })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(15) // header + 14 days
    const yesterday = rows[13]
    expect(within(yesterday).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['3', '1'])
    expect(screen.getByText('Passed runs')).toBeInTheDocument()
    expect(screen.getByText('Failed runs')).toBeInTheDocument()
  })
})

describe('lists', () => {
  test('failure groups link to their detail page with category source and agreement', async () => {
    await renderOverview()
    const list = screen.getByRole('region', { name: 'Top failure groups' })
    expect(within(list).getByRole('link', { name: 'Failed: Timeout (>2.0s) from pytest-timeout.' })).toHaveAttribute(
      'href',
      '/repos/1/failures/11',
    )
    const items = within(list).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('4 occurrences')
    expect(items[0]).toHaveTextContent('timeout')
    expect(items[0]).toHaveTextContent('AI')
    expect(items[0]).toHaveTextContent('agree')
    expect(items[1]).toHaveTextContent('check')
    expect(items[2]).toHaveTextContent('Rules')
    expect(items[2]).toHaveTextContent('1 occurrence')
  })

  test('flaky tests link to the test page with flakiness, failure rate and state', async () => {
    const { user, router } = await renderOverview()
    const list = screen.getByRole('region', { name: 'Top flaky tests' })
    expect(within(list).getByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toHaveAttribute(
      'href',
      '/repos/1/tests/21',
    )
    expect(list).toHaveTextContent('Flakiness 62%')
    expect(list).not.toHaveTextContent('Score')
    expect(list).toHaveTextContent('6 of 30 runs had a failure')
    expect(list).not.toHaveTextContent('runs failed')
    expect(list).toHaveTextContent('Flaky')
    await user.click(within(list).getByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' }))
    expect(router.state.location.pathname).toBe('/repos/1/tests/21')
    expect(await screen.findByRole('heading', { level: 1, name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toBeInTheDocument()
  })

  test('flakiness has a "?" explaining it is not the failure rate', async () => {
    const { user } = await renderOverview()
    const list = screen.getByRole('region', { name: 'Top flaky tests' })
    const toggle = within(list).getByText('?')
    expect(toggle).toHaveAccessibleName('How is “Flakiness” calculated?')
    await user.click(toggle)
    expect(toggle.closest('details')).toHaveAttribute('open')
    expect(list).toHaveTextContent(
      'Flakiness score (0-100%) combines same-commit pass/fail evidence and how often the result flips between runs. It is not the failure rate.',
    )
  })

  test('runs link to GitHub in a new tab safely', async () => {
    await renderOverview()
    const list = screen.getByRole('region', { name: 'Latest runs' })
    const links = within(list).getAllByRole('link', { name: /View on GitHub/ })
    expect(links).toHaveLength(2)
    expect(links[0]).toHaveAttribute('href', 'https://github.com/acme/shop/actions/runs/50581763498')
    for (const link of links) {
      expect(link).toHaveAttribute('target', '_blank')
      expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    }
    const items = within(list).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('Failing')
    expect(items[0]).toHaveTextContent('1 h ago')
    expect(items[0]).toHaveTextContent('1m 42s')
    expect(items[1]).toHaveTextContent('In progress')
    // Long branch names are truncated with an ellipsis; the full name stays in the title.
    const branch = within(items[1]).getByText('feature/x')
    expect(branch).toHaveAttribute('title', 'feature/x')
    expect(branch).toHaveClass('truncate')
  })

  test('each latest run links to its run page, next to the GitHub link', async () => {
    const { user, router } = await renderOverview()
    const list = screen.getByRole('region', { name: 'Latest runs' })
    const [first] = within(list).getAllByRole('listitem')
    const runLink = within(first).getByRole('link', { name: 'main, run details' })
    expect(runLink).toHaveAttribute('href', '/repos/1/runs/31')
    expect(runLink).not.toHaveAttribute('target')
    expect(within(first).getByRole('link', { name: /View on GitHub/ })).toHaveAttribute('target', '_blank')
    await user.click(runLink)
    expect(router.state.location.pathname).toBe('/repos/1/runs/31')
  })
})

describe('states', () => {
  test('an empty repository shows empty states, not errors', async () => {
    server.use(http.get('/api/repos/:repoId/summary', () => HttpResponse.json(emptySummaryFixture(14))))
    await renderOverview()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    for (const title of ['No completed runs', 'No open failure groups', 'No flaky tests', 'No runs yet']) {
      expect(screen.getByRole('heading', { name: title })).toBeInTheDocument()
    }
    expect(screen.queryByRole('img', { name: /Completed runs per day/ })).not.toBeInTheDocument()
  })

  test('an error shows Retry, which refetches', async () => {
    let calls = 0
    server.use(
      http.get('/api/repos/:repoId/summary', () => {
        calls += 1
        return calls <= 2 ? HttpResponse.json({ detail: 'boom' }, { status: 500 }) : HttpResponse.json(summaryFixture())
      }),
    )
    const { user } = renderApp('/repos/1')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not load the overview')
    await user.click(within(alert).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('region', { name: 'Run success rate' })).toHaveTextContent('80%')
    expect(calls).toBe(3)
  })
})
