import { expect, test } from '@playwright/test'
import { CSRF, reopenGroup, signIn } from './support/admin'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

let groupId: string | null = null

test.afterEach(async ({ request }) => {
  // Whatever happened, the group ends up open again.
  if (groupId) await reopenGroup(request, groupId)
  groupId = null
})

test('admin actions need a session and the CSRF header', async ({ page }) => {
  const app = new TestPulse(page)
  await app.openGroup(SEED.groups.babel)
  groupId = new URL(page.url()).pathname.split('/').pop() ?? null
  const summary = page.getByRole('region', { name: 'Failure group summary' })
  const url = `/api/failure-groups/${groupId}`

  // Signed out: no buttons, a note instead, and the API refuses a direct request.
  await expect(summary.getByText('Sign in as admin to make changes')).toBeVisible()
  await expect(summary.getByRole('button', { name: 'Mark resolved' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Re-analyse' })).toHaveCount(0)
  const anonymous = await page.request.patch(url, { data: { status: 'resolved' }, headers: CSRF })
  expect(anonymous.status()).toBe(401)

  // Signed in: the buttons appear and the API accepts the request.
  await signIn(page)
  await expect(summary.getByRole('button', { name: 'Mark resolved' })).toBeVisible()
  const resolved = await page.request.patch(url, { data: { status: 'resolved' }, headers: CSRF })
  expect(resolved.status()).toBe(200)
  const reopened = await page.request.patch(url, { data: { status: 'open' }, headers: CSRF })
  expect(reopened.status()).toBe(200)

  // Same session without the CSRF header: refused.
  const noCsrf = await page.request.patch(url, { data: { status: 'resolved' } })
  expect(noCsrf.status()).toBe(403)
  expect((await noCsrf.json()).detail).toContain('CSRF')

  // Sign out: the buttons are gone again and the session no longer works.
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('button', { name: 'Admin sign in' })).toBeVisible()
  await expect(summary.getByRole('button', { name: 'Mark resolved' })).toHaveCount(0)
  const afterLogout = await page.request.patch(url, { data: { status: 'resolved' }, headers: CSRF })
  expect(afterLogout.status()).toBe(401)
})

test('a wrong password gets the generic error', async ({ page }) => {
  await new TestPulse(page).open()
  await page.getByRole('button', { name: 'Admin sign in' }).click()
  const dialog = page.getByRole('dialog', { name: 'Admin sign in' })
  await dialog.getByLabel('Password').fill('not-the-password')
  await dialog.getByRole('button', { name: 'Sign in' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('Invalid credentials')
  await expect(dialog.getByLabel('Password')).toHaveValue('')
})
