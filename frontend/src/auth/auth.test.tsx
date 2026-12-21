import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { describe, expect, test } from 'vitest'
import { makeGroup } from '../test/failureFixtures'
import { renderApp } from '../test/renderApp'
import { authState, server } from '../test/server'

const GROUP = '/repos/1/failures/11'
const signedOut = () => HttpResponse.json(authState({ authenticated: false, expires_at: null }))

async function renderGroup() {
  const view = renderApp(GROUP)
  await screen.findByRole('heading', { level: 1, name: 'Failed: Timeout (>2.0s) from pytest-timeout.' })
  return view
}

describe('signed out', () => {
  test('actions are hidden behind a short note; reading still works', async () => {
    server.use(http.get('/api/auth/me', signedOut))
    await renderGroup()
    const summary = screen.getByRole('region', { name: 'Failure group summary' })
    expect(await within(summary).findByText(/Sign in as admin to make changes/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark resolved' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Re-analyse' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Admin sign in' })).toBeInTheDocument()
  })

  test('a read-only server says admin actions are disabled', async () => {
    server.use(http.get('/api/auth/me', () => HttpResponse.json(authState({ authenticated: false, admin_enabled: false }))))
    await renderGroup()
    expect(await screen.findByText('Admin actions are disabled on this server')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Admin sign in' })).not.toBeInTheDocument()
    expect(screen.getByText('Read-only')).toHaveAttribute('title', 'Admin actions are disabled on this server')
  })
})

describe('sign in', () => {
  test('signs in with the CSRF header, clears the password field and shows the actions', async () => {
    let signedIn = false
    const sent: { body: unknown; csrf: string | null }[] = []
    server.use(
      http.get('/api/auth/me', () => (signedIn ? HttpResponse.json(authState()) : signedOut())),
      http.post('/api/auth/login', async ({ request }) => {
        sent.push({ body: await request.json(), csrf: request.headers.get('X-TestPulse-CSRF') })
        signedIn = true
        return HttpResponse.json(authState())
      }),
    )
    const { user } = await renderGroup()
    await user.click(await screen.findByRole('button', { name: 'Admin sign in' }))
    const dialog = screen.getByRole('dialog', { name: 'Admin sign in' })
    const password = within(dialog).getByLabelText('Password')
    expect(password).toHaveFocus()
    expect(password).toHaveAttribute('type', 'password')
    await user.type(password, 'correct horse battery')
    await user.click(within(dialog).getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Admin sign in' })).not.toBeInTheDocument())
    expect(sent).toEqual([{ body: { password: 'correct horse battery' }, csrf: '1' }])
    expect(await screen.findByRole('button', { name: 'Mark resolved' })).toBeInTheDocument()
    expect(screen.getByText('Signed in as admin')).toBeInTheDocument()
  })

  test('a wrong password shows a generic error and empties the field', async () => {
    server.use(
      http.get('/api/auth/me', signedOut),
      http.post('/api/auth/login', () => HttpResponse.json({ detail: 'Invalid credentials' }, { status: 401 })),
    )
    const { user } = await renderGroup()
    await user.click(await screen.findByRole('button', { name: 'Admin sign in' }))
    const dialog = screen.getByRole('dialog', { name: 'Admin sign in' })
    await user.type(within(dialog).getByLabelText('Password'), 'not-it')
    await user.click(within(dialog).getByRole('button', { name: 'Sign in' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Invalid credentials')
    expect(within(dialog).getByLabelText('Password')).toHaveValue('')
  })

  test('too many attempts shows when to try again', async () => {
    server.use(
      http.get('/api/auth/me', signedOut),
      http.post('/api/auth/login', () =>
        HttpResponse.json(
          { detail: 'Too many requests. Try again in 840 seconds.' },
          { status: 429, headers: { 'Retry-After': '840' } },
        ),
      ),
    )
    const { user } = await renderGroup()
    await user.click(await screen.findByRole('button', { name: 'Admin sign in' }))
    const dialog = screen.getByRole('dialog', { name: 'Admin sign in' })
    await user.type(within(dialog).getByLabelText('Password'), 'guess')
    await user.click(within(dialog).getByRole('button', { name: 'Sign in' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Too many sign-in attempts. Try again in 14 minutes.',
    )
  })

  test('sign out hides the actions again', async () => {
    let signedIn = true
    server.use(
      http.get('/api/auth/me', () => (signedIn ? HttpResponse.json(authState()) : signedOut())),
      http.post('/api/auth/logout', ({ request }) => {
        expect(request.headers.get('X-TestPulse-CSRF')).toBe('1')
        signedIn = false
        return signedOut()
      }),
    )
    const { user } = await renderGroup()
    await user.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('button', { name: 'Admin sign in' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark resolved' })).not.toBeInTheDocument()
  })
})

describe('action errors', () => {
  test('a 401 from an action opens the sign-in dialog', async () => {
    server.use(
      http.patch('/api/failure-groups/:groupId', () =>
        HttpResponse.json({ detail: 'Sign in as admin to do this' }, { status: 401 }),
      ),
    )
    const { user } = await renderGroup()
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Mark this group resolved?' })
    await user.click(within(confirm).getByRole('button', { name: 'Mark resolved' }))
    expect(await screen.findByRole('dialog', { name: 'Admin sign in' })).toBeInTheDocument()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  test('a 403 "disabled on this server" is shown as is', async () => {
    server.use(
      http.patch('/api/failure-groups/:groupId', () =>
        HttpResponse.json({ detail: 'Admin actions are disabled on this server' }, { status: 403 }),
      ),
    )
    const { user } = await renderGroup()
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Mark this group resolved?' })
    await user.click(within(confirm).getByRole('button', { name: 'Mark resolved' }))
    expect(await within(confirm).findByRole('alert')).toHaveTextContent('Admin actions are disabled on this server')
    expect(screen.queryByRole('dialog', { name: 'Admin sign in' })).not.toBeInTheDocument()
  })

  test('state-changing requests send the CSRF header; reads do not', async () => {
    server.use(http.patch('/api/failure-groups/:groupId', () => HttpResponse.json(makeGroup(11, { status: 'resolved' }))))
    const seen: { method: string; csrf: string | null }[] = []
    server.events.on('request:start', ({ request }) => {
      if (new URL(request.url).pathname.startsWith('/api/failure-groups/11')) {
        seen.push({ method: request.method, csrf: request.headers.get('X-TestPulse-CSRF') })
      }
    })
    const { user } = await renderGroup()
    await user.click(screen.getByRole('button', { name: 'Mark resolved' }))
    await user.click(
      within(screen.getByRole('alertdialog', { name: 'Mark this group resolved?' })).getByRole('button', {
        name: 'Mark resolved',
      }),
    )
    await waitFor(() => expect(seen.some((request) => request.method === 'PATCH')).toBe(true))
    expect(seen.filter((request) => request.method === 'PATCH').map((request) => request.csrf)).toEqual(['1'])
    expect(seen.filter((request) => request.method === 'GET').every((request) => request.csrf === null)).toBe(true)
  })
})
