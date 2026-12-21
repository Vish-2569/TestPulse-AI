import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { afterEach, beforeEach, describe, expect, test } from 'vitest'
import type { FailureGroup, RepoSummary } from '../../api/client'
import type { components } from '../../api/schema'
import { detailOf, failureGroups, makeAnalysis, makeGroup, rulesAnalysis } from '../../test/failureFixtures'
import { summaryFixture } from '../../test/fixtures'
import { renderApp } from '../../test/renderApp'
import { server } from '../../test/server'
import { timing } from './AnalysisCard'

const LIST = '/repos/1/failures'

/** Query strings of every list request, in order, without the fixed page_size. */
function recordListRequests() {
  const requests: string[] = []
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/repos/1/failure-groups') {
      url.searchParams.delete('page_size')
      requests.push(url.searchParams.toString())
    }
  })
  return requests
}

async function renderList(path = LIST) {
  const view = renderApp(path)
  await screen.findByRole('heading', { level: 1, name: 'Failure groups' })
  await screen.findByRole('list', { name: 'Failure groups' }).catch(() => null)
  return view
}

function item(title: string) {
  return screen.getByRole('link', { name: title }).closest('li')!
}

describe('failure group list', () => {
  test('rows show category, source, agreement, counts, Regressed and link to the detail', async () => {
    await renderList()
    const first = item('Failed: Timeout (>2.0s) from pytest-timeout.')
    expect(within(first).getByRole('link')).toHaveAttribute('href', '/repos/1/failures/11')
    expect(first).toHaveTextContent('timeout')
    expect(first).toHaveTextContent('AI')
    expect(first).toHaveTextContent('agree')
    expect(first).toHaveTextContent('4 occurrences')
    expect(first).toHaveTextContent('First seen 2 days ago')
    expect(first).toHaveTextContent('Last seen 2 h ago')
    expect(first).not.toHaveTextContent('Regressed')
    const regressed = item('assert 4.5 == 6')
    expect(regressed).toHaveTextContent('Regressed')
    expect(regressed).toHaveTextContent('check')
    expect(item("ModuleNotFoundError: No module named 'babel'")).toHaveTextContent('Rules')
  })

  test('status tabs update the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    expect(screen.getByRole('button', { name: 'Open' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Resolved' }))
    expect(router.state.location.search).toBe('?status=resolved')
    expect(await screen.findByRole('link', { name: 'Resolved failure' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resolved' })).toHaveAttribute('aria-pressed', 'true')
    expect(requests).toEqual(['status=open&sort=last_seen&page=1', 'status=resolved&sort=last_seen&page=1'])
  })

  test('category and sort update the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    await user.selectOptions(screen.getByLabelText('Category'), 'Dependency')
    expect(router.state.location.search).toBe('?category=dependency')
    await waitFor(() =>
      expect(within(screen.getByRole('list', { name: 'Failure groups' })).getAllByRole('listitem')).toHaveLength(1),
    )
    await user.selectOptions(screen.getByLabelText('Sort by'), 'Occurrences')
    expect(router.state.location.search).toBe('?category=dependency&sort=occurrences')
    await waitFor(() => expect(requests).toHaveLength(3))
    expect(requests[1]).toBe('status=open&category=dependency&sort=last_seen&page=1')
    expect(requests[2]).toBe('status=open&category=dependency&sort=occurrences&page=1')
  })

  test('search is debounced by 300 ms and resets the page', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList(`${LIST}?page=2`)
    const started = Date.now()
    await user.type(screen.getByLabelText('Search'), 'Babel')
    // Typing five letters sends no request with a partial query.
    expect(requests.every((request) => !request.includes('q='))).toBe(true)
    await waitFor(() => expect(router.state.location.search).toBe('?q=Babel'))
    expect(Date.now() - started).toBeGreaterThanOrEqual(300)
    await waitFor(() => expect(requests.at(-1)).toBe('status=open&q=Babel&sort=last_seen&page=1'))
    expect(requests.filter((request) => request.includes('q='))).toHaveLength(1)
    expect(await screen.findByRole('link', { name: "ModuleNotFoundError: No module named 'babel'" })).toBeInTheDocument()
  })

  test('pagination updates the URL and the request', async () => {
    const requests = recordListRequests()
    const { user, router } = await renderList()
    const pages = screen.getByRole('navigation', { name: 'Failure group pages' })
    expect(pages).toHaveTextContent('Showing 1–20 of 23 · page 1 of 2')
    await user.click(within(pages).getByRole('button', { name: 'Next' }))
    expect(router.state.location.search).toBe('?page=2')
    await waitFor(() =>
      expect(screen.getByRole('navigation', { name: 'Failure group pages' })).toHaveTextContent('Showing 21–23 of 23'),
    )
    expect(requests.at(-1)).toBe('status=open&sort=last_seen&page=2')
  })

  test('an empty open list says so', async () => {
    server.use(
      http.get('/api/repos/:repoId/failure-groups', () => HttpResponse.json({ items: [], total: 0, page: 1, page_size: 20 })),
    )
    renderApp(LIST)
    expect(await screen.findByRole('heading', { name: 'No open failure groups' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument()
  })

  test('filters that match nothing offer "Clear filters"', async () => {
    const requests = recordListRequests()
    const { user, router } = renderApp(`${LIST}?category=configuration&q=nothing&sort=occurrences`)
    expect(await screen.findByRole('heading', { name: 'No failure groups match these filters' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(router.state.location.search).toBe('?sort=occurrences')
    expect(await screen.findByRole('link', { name: 'assert 4.5 == 6' })).toBeInTheDocument()
    expect(requests.at(-1)).toBe('status=open&sort=occurrences&page=1')
    expect(screen.getByLabelText('Search')).toHaveValue('')
  })
})

async function renderDetail(groupId: number) {
  const view = renderApp(`${LIST}/${groupId}`)
  await screen.findByRole('heading', { level: 2, name: 'Analysis' })
  return view
}

function analysisCard() {
  return screen.getByRole('region', { name: 'Analysis' })
}

describe('failure group detail', () => {
  beforeEach(() => {
    timing.reanalysisRefetchMs = 20
  })
  afterEach(() => {
    timing.reanalysisRefetchMs = 4000
  })

  test('header shows status, category, dates, occurrences and spread', async () => {
    await renderDetail(12)
    const header = screen.getByRole('region', { name: 'Failure group summary' })
    expect(screen.getByRole('heading', { level: 1, name: 'assert 4.5 == 6' })).toBeInTheDocument()
    expect(header).toHaveTextContent('Regressed')
    expect(header).toHaveTextContent('suspected flaky')
    expect(header).toHaveTextContent('2 days ago')
    expect(header).toHaveTextContent('2 variants · 1 branch')
    expect(header).not.toHaveTextContent('branchs')
  })

  test('a verified AI analysis with agreement and its evidence', async () => {
    await renderDetail(11)
    const card = analysisCard()
    await within(card).findByText('The inventory API test exceeded its 2 s limit.')
    expect(card).toHaveTextContent('time.sleep(5) inside a test limited to 2 seconds')
    expect(card).toHaveTextContent('Remove the sleep or raise the timeout for this test')
    expect(card).toHaveTextContent('Evidence checked')
    expect(card).toHaveTextContent('AI and rules agree')
    expect(card).toHaveTextContent('AI-generated — verify before acting')
    expect(card).toHaveTextContent('AI · gemini-test · prompt v2')
    const evidence = within(card).getByRole('region', { name: 'Evidence' })
    expect(evidence).toHaveTextContent('From the JUnit failure text')
    expect(within(evidence).getAllByRole('listitem').map((line) => line.textContent)).toEqual([
      'L1Failed: Timeout (>2.0s) from pytest-timeout.',
      'L5>       time.sleep(5)',
    ])
  })

  test('a weak analysis explains its warnings and the disagreement', async () => {
    await renderDetail(12)
    const card = analysisCard()
    await within(card).findByText('Check before acting')
    const warnings = within(card).getByRole('list', { name: 'Warnings' })
    expect(within(warnings).getAllByRole('listitem').map((line) => line.textContent)).toEqual([
      'Mentions shop/inventory.py, which is not in the evidence',
      'The cited lines are not error lines',
    ])
    expect(card).toHaveTextContent('AI says Suspected flaky, rules say Timeout — check manually')
  })

  test.each([
    ['ai_disabled', 'AI analysis is turned off'],
    ['ai_rejected', 'The AI answer failed checks'],
    ['ai_pending', 'AI analysis in progress'],
    ['ai_failed', 'AI analysis unavailable'],
  ] as const)('fallback %s shows a note and the rules result', async (reason, note) => {
    server.use(
      http.get('/api/failure-groups/11/analysis', () =>
        HttpResponse.json(rulesAnalysis({ fallback_reason: reason, excerpt_source: 'log' })),
      ),
    )
    await renderDetail(11)
    const card = analysisCard()
    await within(card).findByText(`${note} — showing the rules result.`)
    expect(card).toHaveTextContent('Rules · timeout')
    expect(card).toHaveTextContent('From the CI job log')
    expect(card).not.toHaveTextContent('AI-generated')
  })

  test('no analysis yet', async () => {
    await renderDetail(14)
    expect(await within(analysisCard()).findByRole('heading', { name: 'No analysis yet' })).toBeInTheDocument()
  })

  test('Re-analyse: 202 queues and refetches the analysis', async () => {
    let analysisRequests = 0
    let posts = 0
    server.use(
      http.get('/api/failure-groups/11/analysis', () => {
        analysisRequests += 1
        return HttpResponse.json(makeAnalysis({ summary: analysisRequests > 1 ? 'Fresh analysis' : 'Old analysis' }))
      }),
      http.post('/api/failure-groups/11/analysis', () => {
        posts += 1
        return HttpResponse.json({ job_id: 7 }, { status: 202 })
      }),
    )
    const { user } = await renderDetail(11)
    await within(analysisCard()).findByText('Old analysis')
    await user.click(screen.getByRole('button', { name: 'Re-analyse' }))
    expect(await within(analysisCard()).findByText('Re-analysis queued')).toBeInTheDocument()
    expect(await within(analysisCard()).findByText('Fresh analysis')).toBeInTheDocument()
    expect(posts).toBe(1)
  })

  test('Re-analyse: 409 says AI is disabled', async () => {
    server.use(
      http.post('/api/failure-groups/11/analysis', () =>
        HttpResponse.json({ detail: 'AI analysis is disabled (AI_ENABLED=false)' }, { status: 409 }),
      ),
    )
    const { user } = await renderDetail(11)
    await user.click(screen.getByRole('button', { name: 'Re-analyse' }))
    expect(await within(analysisCard()).findByText('AI is disabled on the server')).toBeInTheDocument()
  })

  test('an unknown group shows "Failure group not found" with a link back', async () => {
    renderApp(`${LIST}/999`)
    expect(await screen.findByRole('heading', { name: 'Failure group not found' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to failure groups' })).toHaveAttribute('href', LIST)
  })

  test('related groups and the collapsible signature', async () => {
    const { user } = await renderDetail(11)
    const related = screen.getByRole('region', { name: 'Related groups' })
    expect(within(related).getByRole('link', { name: 'assert 4.5 == 6' })).toHaveAttribute('href', `${LIST}/12`)
    const summary = screen.getByText('Signature')
    expect(summary.closest('details')).not.toHaveAttribute('open')
    await user.click(summary)
    expect(summary.closest('details')).toHaveAttribute('open')
    expect(summary.closest('details')).toHaveTextContent('tests/test_shop.py:<N>: Failed')
  })

  test('occurrences link to GitHub safely and mark the first one', async () => {
    await renderDetail(11)
    const table = await screen.findByRole('table', { name: 'Runs where this failure occurred, newest first' })
    const links = within(table).getAllByRole('link')
    expect(links).toHaveLength(3)
    expect(links[0]).toHaveAttribute('href', 'https://github.com/acme/shop/actions/runs/50001100/attempts/2')
    // GitHub's run number, not the long id; the workflow name is the title.
    expect(links[0]).toHaveTextContent('#40 (attempt 2)')
    expect(links[0]).not.toHaveTextContent('50001100')
    expect(links[0]).toHaveAttribute('title', 'CI')
    expect(links[1]).toHaveTextContent('#39')
    // A run stored before run numbers were recorded falls back to the id.
    expect(links[2]).toHaveTextContent('Run 50001102')
    for (const link of links) {
      expect(link).toHaveAttribute('target', '_blank')
      expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    }
    const rows = within(table).getAllByRole('row')
    expect(rows[1]).toHaveTextContent('abcdef1')
    expect(rows[1]).not.toHaveTextContent('first')
    expect(rows[3]).toHaveTextContent('first')
  })
})

describe('security', () => {
  const IMG = '<img src=x onerror=alert(1)>'
  const SCRIPT = '<script>alert(1)</script>'

  test('AI and log text render as literal text, never as HTML', async () => {
    server.use(
      http.get('/api/failure-groups/11/analysis', () =>
        HttpResponse.json(
          makeAnalysis({
            summary: `Summary ${IMG}`,
            likely_cause: `Cause ${SCRIPT}`,
            next_step: `Step ${IMG}`,
            evidence: [{ line: 3, text: `E   ${SCRIPT} ${IMG}` }],
          }),
        ),
      ),
      http.get('/api/failure-groups/11', () =>
        HttpResponse.json(detailOf(makeGroup(11, { title: `Title ${IMG}` }))),
      ),
    )
    renderApp(`${LIST}/11`)
    const card = await screen.findByRole('region', { name: 'Analysis' })
    await within(card).findByText(`Summary ${IMG}`)
    expect(card).toHaveTextContent(`Cause ${SCRIPT}`)
    // Exact text, whitespace included: the evidence line is a text node, not parsed HTML.
    const evidence = within(card).getByRole('region', { name: 'Evidence' })
    expect(within(evidence).getByRole('listitem').textContent).toBe(`L3E   ${SCRIPT} ${IMG}`)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(`Title ${IMG}`)
    expect(document.body.querySelector('img')).toBeNull()
    expect(document.body.querySelector('script')).toBeNull()
  })
})

type StatusIn = components['schemas']['FailureGroupStatusIn']

/**
 * A stateful backend for one repository's groups with the real response shapes:
 * PATCH takes FailureGroupStatusIn and answers FailureGroupOut; lists and the summary follow
 * the stored status, so stale caches would show up in the tests.
 */
function statefulBackend(options: { patchDelay?: Promise<void>; failWith?: { status: number; detail: string } } = {}) {
  const groups = new Map(failureGroups().map((group) => [group.id, group]))
  const state = { patches: [] as { id: number; body: StatusIn }[], summaryRequests: 0 }
  const openCount = () => [...groups.values()].filter((group) => group.status === 'open').length
  server.use(
    http.get('/api/failure-groups/:groupId', ({ params }) => {
      const group = groups.get(Number(params.groupId))
      return group
        ? HttpResponse.json(detailOf(group, [...groups.values()]))
        : HttpResponse.json({ detail: 'Failure group not found' }, { status: 404 })
    }),
    http.patch<{ groupId: string }, StatusIn>('/api/failure-groups/:groupId', async ({ params, request }) => {
      const body = await request.json()
      const id = Number(params.groupId)
      state.patches.push({ id, body })
      await options.patchDelay
      if (options.failWith) {
        return HttpResponse.json({ detail: options.failWith.detail }, { status: options.failWith.status })
      }
      const current = groups.get(id)!
      const updated: FailureGroup = {
        ...current,
        status: body.status,
        resolved_at: body.status === 'resolved' ? new Date().toISOString() : null,
      }
      groups.set(id, updated)
      return HttpResponse.json<FailureGroup>(updated)
    }),
    http.get('/api/repos/:repoId/failure-groups', ({ request }) => {
      const status = new URL(request.url).searchParams.get('status') ?? 'open'
      const items = [...groups.values()].filter((group) => status === 'all' || group.status === status)
      return HttpResponse.json({ items: items.slice(0, 20), total: items.length, page: 1, page_size: 20 })
    }),
    http.get('/api/repos/:repoId/summary', () => {
      state.summaryRequests += 1
      return HttpResponse.json<RepoSummary>(summaryFixture(14, { open_failure_groups: openCount() }))
    }),
  )
  return state
}

function summaryRegion() {
  return screen.getByRole('region', { name: 'Failure group summary' })
}

async function confirmIn(dialogName: string, button: string, user: ReturnType<typeof renderApp>['user']) {
  const dialog = screen.getByRole('alertdialog', { name: dialogName })
  await user.click(within(dialog).getByRole('button', { name: button }))
  return dialog
}

describe('resolve and reopen', () => {
  test('confirming sends exactly one PATCH and the badge changes to Resolved', async () => {
    const state = statefulBackend()
    const { user } = await renderDetail(11)
    expect(summaryRegion()).toHaveTextContent('Open')
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Mark this group resolved?' })
    await user.dblClick(within(dialog).getByRole('button', { name: 'Mark resolved' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    expect(state.patches).toEqual([{ id: 11, body: { status: 'resolved' } }])
    expect(summaryRegion()).toHaveTextContent('Resolved')
    expect(screen.getByRole('button', { name: 'Reopen' })).toBeInTheDocument()
  })

  test('shows a pending state and ignores further clicks while the request runs', async () => {
    let release!: () => void
    const state = statefulBackend({ patchDelay: new Promise((resolve) => (release = resolve)) })
    const { user } = await renderDetail(11)
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    await confirmIn('Mark this group resolved?', 'Mark resolved', user)
    const pending = await screen.findByRole('button', { name: 'Resolving…' })
    expect(pending).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    await user.click(pending)
    await user.keyboard('{Escape}')
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
    release()
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    expect(state.patches).toHaveLength(1)
  })

  test('Reopen does the reverse', async () => {
    const state = statefulBackend()
    const { user } = await renderDetail(40)
    expect(summaryRegion()).toHaveTextContent('Resolved')
    await user.click(screen.getByRole('button', { name: 'Reopen' }))
    await confirmIn('Reopen this group?', 'Reopen', user)
    expect(await screen.findByRole('button', { name: 'Mark resolved' })).toBeInTheDocument()
    expect(state.patches).toEqual([{ id: 40, body: { status: 'open' } }])
    expect(summaryRegion()).toHaveTextContent('Open')
  })

  test('an API error is shown inside the dialog, which stays open for a retry', async () => {
    const state = statefulBackend({ failWith: { status: 503, detail: 'database is busy' } })
    const { user } = await renderDetail(11)
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    const dialog = await confirmIn('Mark this group resolved?', 'Mark resolved', user)
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Could not update the status: database is busy')
    expect(within(dialog).getByRole('button', { name: 'Mark resolved' })).toBeEnabled()
    expect(summaryRegion()).toHaveTextContent('Open')
    expect(state.patches).toHaveLength(1)
    // Closing and reopening the dialog starts clean.
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    expect(within(screen.getByRole('alertdialog')).queryByRole('alert')).not.toBeInTheDocument()
  })

  test('Cancel and Escape close the dialog without a request', async () => {
    const state = statefulBackend()
    const { user } = await renderDetail(11)
    const trigger = screen.getByRole('button', { name: 'Mark resolved' })
    await user.click(trigger)
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    await user.click(trigger)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(state.patches).toEqual([])
  })

  test('focus stays inside the dialog', async () => {
    statefulBackend()
    const { user } = await renderDetail(11)
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    const dialog = screen.getByRole('alertdialog')
    const [cancel, confirm] = within(dialog).getAllByRole('button')
    expect(cancel).toHaveFocus()
    await user.tab()
    expect(confirm).toHaveFocus()
    await user.tab()
    expect(cancel).toHaveFocus()
    await user.tab({ shift: true })
    expect(confirm).toHaveFocus()
  })

  test('the Overview open count and the Open list update without a reload', async () => {
    const state = statefulBackend()
    const { user, router } = renderApp('/repos/1')
    expect(await screen.findByRole('region', { name: 'Open failure groups' })).toHaveTextContent('23')
    await router.navigate(LIST)
    // Wait for the Failures page itself. The Overview stays mounted while the route change is
    // pending and its "Top failure groups" has a link with this same name: a bare findByRole
    // could return that link, which React then detaches (the intermittent CI failure).
    const list = await screen.findByRole('list', { name: 'Failure groups' })
    expect(within(list).getByRole('link', { name: 'Failed: Timeout (>2.0s) from pytest-timeout.' })).toBeInTheDocument()
    await router.navigate(`${LIST}/11`)
    await user.click(await screen.findByRole('button', { name: 'Mark resolved' }))
    await confirmIn('Mark this group resolved?', 'Mark resolved', user)
    await screen.findByRole('button', { name: 'Reopen' })

    await router.navigate(LIST)
    // The cached list (still showing the group) renders first; wait for the refetched Open list.
    // Requiring the list itself keeps this from passing before the page has rendered at all.
    await waitFor(() => {
      const openList = screen.getByRole('list', { name: 'Failure groups' })
      expect(within(openList).queryByRole('link', { name: 'Failed: Timeout (>2.0s) from pytest-timeout.' })).not.toBeInTheDocument()
      expect(screen.getByRole('navigation', { name: 'Failure group pages' })).toHaveTextContent('of 22')
    })
    const before = state.summaryRequests
    await router.navigate('/repos/1')
    await waitFor(() => expect(screen.getByRole('region', { name: 'Open failure groups' })).toHaveTextContent('22'))
    expect(state.summaryRequests).toBeGreaterThan(before)
  })
})

