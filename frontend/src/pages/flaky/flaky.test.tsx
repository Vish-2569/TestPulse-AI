import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { makeTestDetail } from '../../test/flakyFixtures'
import { renderApp } from '../../test/renderApp'
import { server } from '../../test/server'

const LIST = '/repos/1/flaky'
const RUN_URL = 'https://github.com/acme/shop/actions/runs/'

/** Query strings of every list request, in order, without the fixed page_size. */
function recordListRequests() {
  const requests: string[] = []
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/repos/1/flaky-tests') {
      url.searchParams.delete('page_size')
      requests.push(url.searchParams.toString())
    }
  })
  return requests
}

async function renderList(path = LIST) {
  const view = renderApp(path)
  await screen.findByRole('heading', { level: 1, name: 'Flaky tests' })
  await screen.findByRole('list', { name: 'Tests' }).catch(() => null)
  return view
}

function row(name: string) {
  return screen.getByRole('link', { name }).closest('li')!
}

describe('flaky tests list', () => {
  test('rows show the name, state, flakiness, failure rate, flips and last failure, and link to the test', async () => {
    await renderList()
    const first = row('tests.test_flaky::test_inventory_sync_is_flaky')
    expect(within(first).getByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toHaveAttribute(
      'href',
      '/repos/1/tests/21',
    )
    expect(within(first).getByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toHaveClass(
      'font-mono',
    )
    expect(first).toHaveTextContent('Flaky')
    expect(first).toHaveTextContent('Flakiness 84%')
    expect(first).toHaveTextContent('8 of 18 runs had a failure')
    expect(first).not.toHaveTextContent('runs failed')
    expect(first).toHaveTextContent('6 flips')
    expect(first).toHaveTextContent('Last failure 3 h ago')
    expect(row('tests.test_cart::test_discount_rounding')).toHaveTextContent('1 flip')
  })

  test('flakiness has the same "?" explanation as the Overview', async () => {
    const { user } = await renderList()
    const first = row('tests.test_flaky::test_inventory_sync_is_flaky')
    const toggle = within(first).getByText('?')
    expect(toggle).toHaveAccessibleName('How is “Flakiness” calculated?')
    await user.click(toggle)
    expect(first).toHaveTextContent(
      'Flakiness score (0-100%) combines same-commit pass/fail evidence and how often the result flips between runs. It is not the failure rate.',
    )
  })

  test('state tabs update the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    expect(screen.getByRole('button', { name: 'Flaky' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Failing' }))
    expect(router.state.location.search).toBe('?state=failing')
    expect(await screen.findByRole('link', { name: 'tests.test_checkout::test_tax_total' })).toBeInTheDocument()
    expect(row('tests.test_checkout::test_tax_total')).toHaveTextContent('10 of 10 runs had a failure')
    await user.click(screen.getByRole('button', { name: 'Not enough data' }))
    expect(router.state.location.search).toBe('?state=insufficient_data')
    expect(await screen.findByRole('link', { name: 'tests.test_new::test_brand_new' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'All' }))
    expect(router.state.location.search).toBe('?state=all')
    await waitFor(() =>
      expect(screen.getByRole('navigation', { name: 'Test pages' })).toHaveTextContent('Showing 1–20 of 25'),
    )
    expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true')
    expect(requests).toEqual([
      'state=flaky&sort=score&page=1',
      'state=failing&sort=score&page=1',
      'state=insufficient_data&sort=score&page=1',
      'state=all&sort=score&page=1',
    ])
  })

  test('sort updates the URL and the request and resets the page', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList(`${LIST}?page=2`)
    await user.selectOptions(screen.getByLabelText('Sort by'), 'Failure rate')
    expect(router.state.location.search).toBe('?sort=failure_rate')
    await waitFor(() => expect(requests.at(-1)).toBe('state=flaky&sort=failure_rate&page=1'))
    await user.selectOptions(screen.getByLabelText('Sort by'), 'Last failure')
    expect(router.state.location.search).toBe('?sort=last_failure')
    await waitFor(() => expect(requests.at(-1)).toBe('state=flaky&sort=last_failure&page=1'))
  })

  test('search is debounced by 300 ms and resets the page', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList(`${LIST}?page=2`)
    const started = Date.now()
    await user.type(screen.getByLabelText('Search'), 'inventory')
    expect(requests.every((request) => !request.includes('q='))).toBe(true)
    await waitFor(() => expect(router.state.location.search).toBe('?q=inventory'))
    expect(Date.now() - started).toBeGreaterThanOrEqual(300)
    await waitFor(() => expect(requests.at(-1)).toBe('state=flaky&q=inventory&sort=score&page=1'))
    expect(requests.filter((request) => request.includes('q='))).toHaveLength(1)
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Tests' })).getAllByRole('listitem')).toHaveLength(1))
  })

  test('pagination updates the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    const pages = screen.getByRole('navigation', { name: 'Test pages' })
    expect(pages).toHaveTextContent('Showing 1–20 of 22 · page 1 of 2')
    await user.click(within(pages).getByRole('button', { name: 'Next' }))
    expect(router.state.location.search).toBe('?page=2')
    await waitFor(() =>
      expect(screen.getByRole('navigation', { name: 'Test pages' })).toHaveTextContent('Showing 21–22 of 22'),
    )
    expect(requests.at(-1)).toBe('state=flaky&sort=score&page=2')
  })

  test('no flaky tests shows how detection works', async () => {
    server.use(
      http.get('/api/repos/:repoId/flaky-tests', () => HttpResponse.json({ items: [], total: 0, page: 1, page_size: 20 })),
    )
    renderApp(LIST)
    expect(await screen.findByRole('heading', { name: 'No flaky tests detected' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'A test is marked flaky when it both passes and fails on the same commit, or when its result keeps flipping between runs on the default branch.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear search' })).not.toBeInTheDocument()
  })

  test('a search that matches nothing offers "Clear search"', async () => {
    const { user, router } = renderApp(`${LIST}?q=nothing&sort=last_failure`)
    expect(await screen.findByRole('heading', { name: 'No tests match this search' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(router.state.location.search).toBe('?sort=last_failure')
    expect(await screen.findByRole('link', { name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toBeInTheDocument()
  })
})

async function renderTest(id: number) {
  const view = renderApp(`/repos/1/tests/${id}`)
  await screen.findByRole('heading', { level: 2, name: /^Why it's marked/ })
  return view
}

describe('test page', () => {
  test('the header shows name, state, flakiness, pass rate and durations on the default branch', async () => {
    const urls: string[] = []
    server.events.on('request:start', ({ request }) => urls.push(new URL(request.url).pathname + new URL(request.url).search))
    await renderTest(21)
    expect(screen.getByRole('heading', { level: 1, name: 'tests.test_flaky::test_inventory_sync_is_flaky' })).toBeInTheDocument()
    const summary = screen.getByRole('region', { name: 'Test summary' })
    expect(summary).toHaveTextContent('Flaky')
    const value = (term: string) =>
      [...summary.querySelectorAll('dt')].find((dt) => dt.textContent?.startsWith(term))?.nextElementSibling?.textContent
    expect(value('Flakiness')).toBe('84%')
    expect(value('Pass rate on main')).toBe('56%10 of 18 results passed')
    expect(value('Median duration')).toBe('0.04 s')
    expect(value('p90 duration')).toBe('1.5 s')
    const [flakinessHelp, passRateHelp] = within(summary).getAllByText('?')
    expect(flakinessHelp).toHaveAccessibleName('How is “Flakiness” calculated?')
    expect(passRateHelp).toHaveAccessibleName('How is the pass rate counted?')
    expect(passRateHelp.closest('details')).toHaveTextContent(
      'Each run tests 2 variants (e.g. py3.11 and py3.12), so 9 runs give 18 results.',
    )
    expect(urls).toContain('/api/tests/21?branch=main')
    expect(urls).toContain('/api/tests/21/history?limit=60')
  })

  test.each([
    [
      21,
      'Why it\'s marked “Flaky”',
      [
        'Passed and failed on the same commit 219b7e9 (2 passed, 1 failed)',
        'Result flipped 4 times in 17 runs (flip rate 25%; threshold 10%)',
      ],
    ],
    [
      50,
      'Why it\'s marked “Failing”',
      ['Failed in each of the last 3 runs on main', '10 of 10 runs had a failure, never passing and failing on the same commit'],
    ],
    [51, 'Why it\'s marked “Stable”', ['Same result in all 20 runs on main']],
    [52, 'Why it\'s marked “Not enough data”', ['Only 3 runs; at least 5 are needed']],
  ])('test %i explains its verdict in plain sentences', async (id, title, sentences) => {
    await renderTest(id)
    const verdict = screen.getByRole('region', { name: title })
    expect(within(verdict).getAllByRole('listitem').map((item) => item.textContent)).toEqual(sentences)
    expect(verdict).toHaveTextContent('Based on the last 30 runs with test results on main.')
  })

  test('history squares are links with labels, symbols, tooltips, target and rel', async () => {
    await renderTest(21)
    const history = screen.getByRole('region', { name: 'Run history on main' })
    const squares = await within(history).findAllByRole('link')
    expect(squares).toHaveLength(7)
    const failed = within(history).getByRole('link', { name: 'Run #21, commit 847ad27, failed, 0.04 s' })
    expect(failed).toHaveAttribute('href', `${RUN_URL}7021`)
    expect(failed).toHaveAttribute('title', 'Run #21, commit 847ad27, failed, 0.04 s')
    expect(failed).toHaveTextContent('✗')
    expect(within(history).getByRole('link', { name: 'Run #21, commit 847ad27, passed, 0.04 s' })).toHaveTextContent('✓')
    expect(within(history).getByRole('link', { name: 'Run #20, commit 219b7e9, skipped, < 0.01 s' })).toHaveTextContent('–')
    expect(within(history).getByRole('link', { name: 'Run #20, commit 219b7e9, error' })).toHaveTextContent('✗')
    for (const square of squares) {
      expect(square).toHaveAttribute('target', '_blank')
      expect(square).toHaveAttribute('rel', 'noopener noreferrer')
    }
    const legend = within(history).getByRole('list', { name: 'Legend' })
    expect(within(legend).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '✓Passed',
      '✗Failed',
      '✗Error',
      '–Skipped',
    ])
  })

  test('one row per variant, oldest run on the left, columns aligned', async () => {
    await renderTest(21)
    const history = screen.getByRole('region', { name: 'Run history on main' })
    const older = await within(history).findByRole('group', { name: 'Variant py3.11' })
    const newer = within(history).getByRole('group', { name: 'Variant py3.12' })
    expect(within(older).getAllByRole('link').map((link) => link.getAttribute('aria-label')?.split(',')[0])).toEqual([
      'Run #18',
      'Run #19',
      'Run #20',
      'Run #21',
    ])
    expect(within(newer).getAllByRole('link').map((link) => link.getAttribute('aria-label')?.split(',')[0])).toEqual([
      'Run #19',
      'Run #20',
      'Run #21',
    ])
    // py3.12 did not run in #18: an empty slot keeps #19 under #19.
    const cells = (group: HTMLElement) => group.children
    expect(cells(older)).toHaveLength(4)
    expect(cells(newer)).toHaveLength(4)
    expect(cells(newer)[0]).toHaveAttribute('aria-hidden', 'true')
  })

  test('a visually hidden table holds the same history', async () => {
    await renderTest(21)
    const table = await screen.findByRole('table', { name: 'Run history, newest first' })
    expect(table).toHaveClass('sr-only')
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(8)
    expect(within(rows[1]).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
      'Run #21',
      '847ad27',
      'py3.11',
      'failed',
      '0.04 s',
    ])
  })

  test('same-commit evidence lists the commit, counts and run links', async () => {
    await renderTest(21)
    const evidence = screen.getByRole('region', { name: 'Passed and failed on the same commit' })
    expect(within(evidence).getByText('219b7e9')).toHaveAttribute('title', '219b7e9c0d1e2f3a4b5c6d7e8f9012345678abcd')
    expect(evidence).toHaveTextContent('3 results on 2 runs: 2 passed, 1 failed')
    const passed = within(evidence).getByRole('link', { name: '#19 (3.11 passed, 3.12 passed)' })
    expect(passed).toHaveAttribute('title', 'py3.11 passed, py3.12 passed')
    // Sighted users see symbols; the status words are for screen readers only.
    expect([...passed.querySelectorAll('[aria-hidden="true"]')].map((symbol) => symbol.textContent)).toEqual(['✓', '✓'])
    expect(passed).toHaveAttribute('href', `${RUN_URL}7019`)
    expect(passed).toHaveAttribute('target', '_blank')
    expect(passed).toHaveAttribute('rel', 'noopener noreferrer')
    const mixed = within(evidence).getByRole('link', { name: '#20 (3.11 error, 3.12 skipped)' })
    expect(mixed).toHaveAttribute('href', `${RUN_URL}7020`)
    expect([...mixed.querySelectorAll('[aria-hidden="true"]')].map((symbol) => symbol.textContent)).toEqual(['✗', '–'])
  })

  test('links to the failure group when there is one', async () => {
    const { user, router } = await renderTest(21)
    const link = screen.getByRole('link', { name: 'See failure group' })
    expect(link).toHaveAttribute('href', '/repos/1/failures/12')
    await user.click(link)
    expect(router.state.location.pathname).toBe('/repos/1/failures/12')
  })

  test('no failure group link, same-commit section or history for a stable test without them', async () => {
    await renderTest(51)
    expect(screen.queryByRole('link', { name: 'See failure group' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Passed and failed on the same commit' })).not.toBeInTheDocument()
    expect(await screen.findByText('No results on main yet.')).toBeInTheDocument()
  })

  test('says when the stored verdict is older than the evidence', async () => {
    const stale = makeTestDetail(21)
    stale.flaky = { ...stale.flaky!, state: 'stable' }
    server.use(http.get('/api/tests/:testId', () => HttpResponse.json(stale)))
    await renderTest(21)
    expect(screen.getByRole('region', { name: 'Why it\'s marked “Flaky”' })).toHaveTextContent(
      'The list still shows “Stable” from the last scoring',
    )
  })

  test('an unknown test shows "Test not found" with a link back', async () => {
    renderApp('/repos/1/tests/999')
    expect(await screen.findByRole('heading', { name: 'Test not found' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to flaky tests' })).toHaveAttribute('href', '/repos/1/flaky')
  })

  test('the test page highlights the Flaky tests tab', async () => {
    await renderTest(21)
    const nav = screen.getByRole('navigation', { name: 'Repository sections' })
    expect(within(nav).getByRole('link', { name: 'Flaky tests' })).toHaveAttribute('aria-current', 'page')
  })
})
